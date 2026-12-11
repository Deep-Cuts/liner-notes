"""The service: what the web page asks for, and the work behind it."""

from __future__ import annotations

import datetime as dt
import json
import random
import threading
import time
import urllib.request
from pathlib import Path

from . import cartridge, dat, devices, history, library, systems
from .config import Config
from .jobs import Runner
from .store import Store
from .wiki import client as wclient
from .wiki import wikidata, wikipedia

FACT_ORDER = list(wikidata.FACTS)
PEOPLE = {"P170", "P287", "P57", "P162", "P943", "P86"}
COMPANIES = {"P178", "P123"}


class Service:
    def __init__(self, config: Config, store: Store | None = None, knulli=None):
        self.config = config
        self.store = store or Store(config.db)
        self.jobs = Runner(self.store)
        self.keys = devices.Keys(config.data)
        self.knulli = knulli or devices.Knulli(self.keys)
        self.dats = dat.Index(config.dats) if config.dats else None
        self._client = None
        self._client_key = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._cartridges = threading.BoundedSemaphore(2)  # each read can take 96 MB

    # -- settings ----------------------------------------------------------------------

    def contact(self) -> str:
        return (self.store.setting("contact") or self.config.contact or "").strip()

    def settings(self) -> dict:
        return {
            "contact": self.contact(),
            "contact_from_env": bool(self.config.contact and not self.store.setting("contact")),
            "interval": float(self.store.setting("interval", 1.0)),
            "discord": bool(self.store.setting("discord")),
            "auto_library_hours": int(self.store.setting("auto_library_hours", 6)),
            "auto_history": bool(self.store.setting("auto_history", True)),
            "libraries": [{"name": l.name, "path": str(l.path)} for l in self.config.libraries],
            "dats": str(self.config.dats) if self.config.dats else "",
            "version": __import__("linernotes").__version__,
        }

    def update_settings(self, body: dict) -> dict:
        if "contact" in body:
            c = str(body["contact"] or "").strip()
            if c:
                wclient.user_agent(c)  # validates
            self.store.set_setting("contact", c)
        if "interval" in body:
            self.store.set_setting("interval", max(wclient.MIN_INTERVAL_FLOOR, float(body["interval"])))
        if "discord" in body:
            url = str(body["discord"] or "").strip()
            if url and not url.startswith(("https://discord.com/api/webhooks/",
                                           "https://discordapp.com/api/webhooks/")):
                raise ValueError("That is not a Discord webhook URL.")
            self.store.set_setting("discord", url)
        if "auto_library_hours" in body:
            self.store.set_setting("auto_library_hours", max(0, int(body["auto_library_hours"])))
        if "auto_history" in body:
            self.store.set_setting("auto_history", bool(body["auto_history"]))
        return self.settings()

    def client(self) -> wclient.Polite:
        # One client for the life of the process; a settings change updates
        # it in place, so a running sync and a search never pace separately.
        contact, interval = self.contact(), float(self.store.setting("interval", 1.0))
        with self._lock:
            if self._client is None:
                self._client = wclient.Polite(contact, min_interval=interval)
            else:
                self._client.configure(contact, interval)
            return self._client

    # -- library -----------------------------------------------------------------------

    def scan_library(self) -> object:
        def work(job):
            report = {}
            for lib in self.config.libraries:
                if not lib.path.is_dir():
                    self.store.log("library", f"{lib.path} is not a folder")
                    continue
                report[lib.name] = library.save(self.store, lib.name, lib.path,
                                                progress=lambda m: setattr(job, "progress", m))
            total = self.store.one("SELECT COUNT(*) n FROM games")["n"]
            self.store.log("library", f"Library read: {total} games")
            if self.contact():
                for sid in history.library_systems(self.store):
                    history.match_system(self.store, sid, only_new=True)
            return report
        return self.jobs.submit("library", "scan", "Reading the library", work)

    def sync_history(self, systems_: list[str] | None = None, force: bool = False):
        if not self.contact():
            raise wclient.ContactMissing(
                "Add a contact under Settings first: Wikimedia asks every client for one.")

        def work(job):
            report = history.sync(self.store, self.client(), systems_, stop=job.stop,
                                  progress=lambda m: setattr(job, "progress", m),
                                  force_catalog=force)
            a = report["articles"]
            self.store.log("history", f"History sync: {a.get('fetched', 0)} articles read, "
                           f"{a.get('changed', 0)} changed, {self.client().requests} requests so far")
            return report
        return self.jobs.submit("wiki", "history", "Gathering history from Wikipedia", work)

    # -- queries ---------------------------------------------------------------------------

    def _cards(self, rows: list[dict]) -> list[dict]:
        out = []
        for r in rows:
            out.append({
                "key": r["key"], "name": r["name"], "system": r["system"],
                "system_name": systems.display(r["system"]), "year": r.get("year"),
                "cover": bool(r.get("cover")),
                "notes": bool(r.get("article_title")),
                "words": r.get("words") or 0,
            })
        return out

    CARD_SQL = """SELECT g.key, g.name, g.system, g.year, g.cover, a.title AS article_title, a.words
                  FROM games g
                  LEFT JOIN matches m ON m.key = g.key
                  LEFT JOIN items i ON i.qid = m.qid
                  LEFT JOIN articles a ON a.title = i.enwiki
                  WHERE g.hidden = 0"""

    def home(self) -> dict:
        today = dt.date.today()
        md = f"-{today.month:02d}-{today.day:02d}"
        on_day = self.store.all(self.CARD_SQL + " AND g.released LIKE ? ORDER BY g.year LIMIT 40",
                                (f"%{md}",))
        recent = self.store.all(self.CARD_SQL + " ORDER BY g.added_at DESC LIMIT 30")
        rich = self.store.all(self.CARD_SQL + " AND a.words > 1500 ORDER BY RANDOM() LIMIT 30")
        random_ = self.store.all(self.CARD_SQL + " AND g.cover != '' ORDER BY RANDOM() LIMIT 30")
        featured = self.store.all(
            """SELECT g.key, g.name, g.system, g.year, g.screenshots, g.cover, a.lead, a.title, a.revid
               FROM games g JOIN matches m ON m.key=g.key JOIN items i ON i.qid=m.qid
               JOIN articles a ON a.title=i.enwiki
               WHERE g.hidden=0 AND g.screenshots != '[]' AND a.words > 800
               ORDER BY RANDOM() LIMIT 6""")
        if not featured:
            featured = self.store.all(
                """SELECT g.key, g.name, g.system, g.year, g.screenshots, g.cover, g.description AS lead,
                          NULL AS title, NULL AS revid FROM games g
                   WHERE g.hidden=0 AND g.screenshots != '[]' ORDER BY RANDOM() LIMIT 6""")
        heroes = []
        for f in featured:
            heroes.append({"key": f["key"], "name": f["name"], "year": f["year"],
                           "system_name": systems.display(f["system"]),
                           "shots": len(json.loads(f["screenshots"] or "[]")),
                           "blurb": _first_sentences(f["lead"] or "", 2),
                           "from_wikipedia": bool(f["title"]),
                           "article": f["title"],
                           "article_url": wikipedia.revision_url(f["title"], f["revid"])
                           if f["title"] and f["revid"] else
                           (wikipedia.page_url(f["title"]) if f["title"] else None)})
        counts = self.store.one(
            """SELECT COUNT(*) AS games, COUNT(DISTINCT g.system) AS systems,
                      SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes
               FROM games g LEFT JOIN matches m ON m.key=g.key LEFT JOIN items i ON i.qid=m.qid
               LEFT JOIN articles a ON a.title=i.enwiki WHERE g.hidden=0""")
        shelves = [
            {"id": "today", "title": f"Released on this day, {today.strftime('%B')} {today.day}",
             "games": self._cards(on_day)},
            {"id": "rich", "title": "Long liner notes", "games": self._cards(rich)},
            {"id": "recent", "title": "Recently added", "games": self._cards(recent)},
            {"id": "random", "title": "Pulled from the shelf", "games": self._cards(random_)},
        ]
        return {"heroes": heroes, "shelves": [s for s in shelves if s["games"]],
                "counts": counts, "needs_contact": not self.contact()}

    def systems_list(self) -> list[dict]:
        rows = self.store.all(
            """SELECT g.system, COUNT(*) AS games,
                      SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes,
                      MIN(CASE WHEN g.cover != '' THEN g.key END) AS sample
               FROM games g LEFT JOIN matches m ON m.key=g.key LEFT JOIN items i ON i.qid=m.qid
               LEFT JOIN articles a ON a.title=i.enwiki
               WHERE g.hidden=0 GROUP BY g.system""")
        out = []
        for r in rows:
            s = systems.get(r["system"])
            out.append({"id": r["system"], "name": systems.display(r["system"]),
                        "maker": s.maker if s else "", "year": s.year if s else None,
                        "kind": s.kind if s else "", "games": r["games"],
                        "notes": r["notes"] or 0})
        out.sort(key=lambda s: (s["year"] or 9999, s["name"]))
        return out

    def games(self, system: str = "", q: str = "", decade: int | None = None,
              notes: bool = False, sort: str = "name", offset: int = 0, limit: int = 120) -> dict:
        sql = self.CARD_SQL
        args: list = []
        if system:
            sql += " AND g.system = ?"
            args.append(system)
        if q:
            for word in q.split()[:6]:
                sql += " AND (g.name LIKE ? OR g.developer LIKE ? OR g.publisher LIKE ?)"
                like = f"%{word}%"
                args += [like, like, like]
        if decade:
            sql += " AND g.year >= ? AND g.year < ?"
            args += [decade, decade + 10]
        if notes:
            sql += " AND a.title IS NOT NULL"
        total = self.store.one(f"SELECT COUNT(*) AS n FROM ({sql})", args)["n"]
        order = {"name": "g.sort_name", "year": "g.year IS NULL, g.year, g.sort_name",
                 "added": "g.added_at DESC", "notes": "a.words IS NULL, a.words DESC"}.get(sort, "g.sort_name")
        rows = self.store.all(sql + f" ORDER BY {order} LIMIT ? OFFSET ?",
                              args + [max(1, min(limit, 500)), max(0, offset)])
        return {"total": total, "games": self._cards(rows)}

    def timeline(self) -> dict:
        rows = self.store.all(
            """SELECT g.year, COUNT(*) AS games,
                      SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes
               FROM games g LEFT JOIN matches m ON m.key=g.key LEFT JOIN items i ON i.qid=m.qid
               LEFT JOIN articles a ON a.title=i.enwiki
               WHERE g.hidden=0 AND g.year IS NOT NULL GROUP BY g.year ORDER BY g.year""")
        firsts = {}
        for s in systems.SYSTEMS:
            firsts.setdefault(s.year, []).append(s.name)
        present = {r["system"] for r in self.store.all("SELECT DISTINCT system FROM games")}
        launches = [{"year": s.year, "name": s.name, "id": s.id} for s in systems.SYSTEMS
                    if s.id in present]
        return {"years": rows, "launches": sorted(launches, key=lambda l: l["year"])}

    def year(self, year: int) -> dict:
        rows = self.store.all(self.CARD_SQL + " AND g.year = ? ORDER BY g.released, g.sort_name",
                              (int(year),))
        return {"year": year, "games": self._cards(rows)}

    # -- one game -----------------------------------------------------------------------------

    def game(self, key: str) -> dict | None:
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            return None
        m = self.store.one("SELECT * FROM matches WHERE key=?", (key,))
        item = article = None
        facts: list[dict] = []
        links: list[dict] = []
        releases: list[dict] = []
        if m and m["qid"]:
            item = self.store.one("SELECT * FROM items WHERE qid=?", (m["qid"],))
        if item:
            data = json.loads(item["facts"] or "{}")
            raw = data.get("facts", {})
            ids = data.get("identifiers", {})
            names = {r["qid"]: r for r in self._labels(raw)}
            for prop in FACT_ORDER:
                if prop not in raw or prop == "P577":
                    continue
                vals = []
                for v in raw[prop]:
                    if "id" in v:
                        lab = names.get(v["id"], {})
                        vals.append({"text": lab.get("label") or v["id"], "qid": v["id"],
                                     "wiki": lab.get("enwiki")})
                    elif "text" in v:
                        vals.append({"text": v["text"]})
                if vals:
                    facts.append({"prop": prop, "label": wikidata.FACTS[prop], "values": vals,
                                  "group": "people" if prop in PEOPLE else
                                  "companies" if prop in COMPANIES else "work"})
            for v in raw.get("P577", []):
                if v.get("date"):
                    places = [names.get(p, {}).get("label") or p for p in v.get("places", [])]
                    plat = names.get(v.get("platform"), {}).get("label") if v.get("platform") else None
                    releases.append({"date": v["date"], "places": places, "platform": plat})
            releases.sort(key=lambda r: r["date"])
            links.append({"label": "Wikidata", "url": f"https://www.wikidata.org/wiki/{m['qid']}"})
            for prop, (label, fmt) in wikidata.IDENTIFIERS.items():
                if prop in ids and not any(l["label"] == label for l in links):
                    links.append({"label": label, "url": fmt.format(ids[prop])})
            if item["enwiki"]:
                article = self.store.one("SELECT * FROM articles WHERE title=?", (item["enwiki"],))
        if article:
            links.insert(0, {"label": "Wikipedia", "url": wikipedia.page_url(article["title"])})
        tcrf_title = (item or {}).get("label") or g["name"]
        links.append({"label": "The Cutting Room Floor (search)",
                      "url": "https://tcrf.net/index.php?search=" + urllib.request.quote(tcrf_title)})
        cands = json.loads(m["candidates"]) if m and m["candidates"] else []
        on = self.store.all(
            """SELECT d.id, d.name, f.path FROM device_files f JOIN devices d ON d.id=f.device_id
               WHERE f.game_key=?""", (key,))
        transfers = self.store.all(
            """SELECT t.*, d.name AS device FROM transfers t JOIN devices d ON d.id=t.device_id
               WHERE t.game_key=? ORDER BY t.id DESC LIMIT 5""", (key,))
        art = None
        sections = []
        if article:
            sections = json.loads(article["sections"] or "[]")
            art = {"title": article["title"], "revid": article["revid"],
                   "url": wikipedia.page_url(article["title"]),
                   "revision_url": wikipedia.revision_url(article["title"], article["revid"]),
                   "lead": article["lead"], "sections": sections, "words": article["words"],
                   "fetched_at": article["fetched_at"]}
        # Links inside the article that are other games in this library.
        local = {}
        if art:
            titles = set()
            import re
            for h in [art["lead"]] + [s["html"] for s in sections]:
                titles.update(re.findall(r'data-wiki="([^"]+)"', h))
            if titles:
                import html as _html
                titles = {_html.unescape(t) for t in titles}
                qmarks = ",".join("?" * len(titles))
                for r in self.store.all(
                        f"""SELECT i.enwiki, MIN(g.key) AS key FROM items i
                            JOIN matches m ON m.qid=i.qid JOIN games g ON g.key=m.key
                            WHERE i.enwiki IN ({qmarks}) GROUP BY i.enwiki""", list(titles)):
                    if r["key"] != key:
                        local[r["enwiki"]] = r["key"]
        sysdef = systems.get(g["system"])
        devices_ = [{"id": d["id"], "name": d["name"]} for d in self.store.all(
            "SELECT id, name FROM devices ORDER BY name")]
        return {
            "key": g["key"], "name": g["name"], "system": g["system"],
            "system_name": systems.display(g["system"]), "path": g["path"],
            "year": g["year"], "released": g["released"], "developer": g["developer"],
            "publisher": g["publisher"], "genre": g["genre"], "players": g["players"],
            "description": g["description"], "size": g["size"],
            "cover": bool(g["cover"]), "shots": len(json.loads(g["screenshots"] or "[]")),
            "match": {"qid": m["qid"] if m else None, "method": m["method"] if m else None,
                      "score": m["score"] if m else None, "candidates": cands,
                      "label": item["label"] if item else None,
                      "description": item["description"] if item else None},
            "facts": facts, "releases": releases, "article": art, "links": links,
            "local_links": local, "on_devices": on, "transfers": transfers,
            "devices": devices_, "has_header": bool(sysdef and sysdef.header),
            "contact": bool(self.contact()),
        }

    def _labels(self, raw: dict) -> list[dict]:
        ids = set()
        for vals in raw.values():
            for v in vals:
                if v.get("id"):
                    ids.add(v["id"])
                for p in v.get("places", []):
                    ids.add(p)
                if v.get("platform"):
                    ids.add(v["platform"])
        if not ids:
            return []
        q = ",".join("?" * len(ids))
        return self.store.all(f"SELECT qid, label, enwiki FROM labels WHERE qid IN ({q})", list(ids))

    def cartridge(self, key: str) -> dict:
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            return {}
        lib = self.config.library(g["library"])
        sysdef = systems.get(g["system"])
        if not lib:
            return {}
        path = cartridge.file_for(lib.path, g["folder"], g["path"])
        if not path:
            return {"facts": [], "note": "This game is a folder of files, not a single cartridge image."}
        size, mtime = cartridge.stat_key(path)
        cached = self.store.one("SELECT * FROM cartridge WHERE key=?", (key,))
        if cached and cached["size"] == size and cached["mtime"] == mtime:
            out = json.loads(cached["facts"])
        else:
            with self._cartridges:
                out = cartridge.describe(path, sysdef.header if sysdef else "")
            self.store.run("INSERT OR REPLACE INTO cartridge(key, size, mtime, crc32, sha1, facts) "
                           "VALUES(?,?,?,?,?,?)", (key, size, mtime, out.get("crc32"),
                                                   out.get("sha1"), json.dumps(out)))
        if self.dats and sysdef and sysdef.dat and out.get("crc32"):
            hit = self.dats.lookup(sysdef.dat, out)
            if hit:
                out["dat"] = hit
        return out

    def media(self, key: str, which: str) -> Path | None:
        g = self.store.one("SELECT library, cover, screenshots FROM games WHERE key=?", (key,))
        if not g:
            return None
        lib = self.config.library(g["library"])
        if not lib:
            return None
        if which == "cover":
            rel = g["cover"]
        else:
            shots = json.loads(g["screenshots"] or "[]")
            try:
                rel = shots[int(which)]
            except (ValueError, IndexError):
                return None
        if not rel:
            return None
        p = (lib.path / rel)
        try:
            p.resolve().relative_to(lib.path.resolve())
        except ValueError:
            return None
        return p if p.is_file() else None

    def candidates(self, key: str, text: str = "") -> list[dict]:
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            return []
        if text:
            if not self.contact():
                raise wclient.ContactMissing("Add a contact under Settings to search Wikidata.")
            return wikidata.search(self.client(), text)
        cat = history.load_catalog(self.store, g["system"])
        from . import match
        return match.Index(cat).candidates(dict(g), limit=8) if cat else []

    def pin(self, key: str, qid: str | None) -> dict:
        if not self.store.one("SELECT 1 AS x FROM games WHERE key=?", (key,)):
            raise KeyError(key)
        if qid == "auto":
            history.unpin(self.store, key)
            g = self.store.one("SELECT system FROM games WHERE key=?", (key,))
            history.match_system(self.store, g["system"])
        else:
            history.pin(self.store, key, qid or None)
        if self.contact():
            self.jobs.submit("wiki", f"pin:{key}", "Reading the chosen article",
                             lambda job: history.refresh_game(self.store, self.client(), key))
        return {"ok": True}

    # -- devices --------------------------------------------------------------------------------

    def devices(self) -> list[dict]:
        out = []
        for d in self.store.all("SELECT * FROM devices ORDER BY name"):
            counts = self.store.all(
                "SELECT system, COUNT(*) n, SUM(CASE WHEN game_key IS NOT NULL THEN 1 ELSE 0 END) known "
                "FROM device_files WHERE device_id=? GROUP BY system ORDER BY n DESC", (d["id"],))
            d["systems"] = [{"id": c["system"], "name": systems.display(c["system"]), "games": c["n"],
                             "known": c["known"]} for c in counts]
            d["folders"] = json.loads(d["folders"] or "{}")
            d["status"] = json.loads(d["status"] or "{}") if (d["status"] or "").startswith("{") else {}
            out.append(d)
        return out

    def save_device(self, body: dict, device_id: int | None = None) -> dict:
        name = str(body.get("name") or "").strip()[:60]
        host = str(body.get("host") or "").strip()
        if not name or not host:
            raise ValueError("A device needs a name and a host (its address on your network).")
        port = int(body.get("port") or 22)
        user = str(body.get("user") or "root").strip() or "root"
        roms = str(body.get("roms_path") or "/userdata/roms").strip() or "/userdata/roms"
        folders = body.get("folders") or {}
        if not isinstance(folders, dict):
            raise ValueError("folders must be an object")
        for v in folders.values():
            devices.safe_rel(str(v))
        probe = {"host": host, "user": user, "port": port, "roms_path": roms}
        self.knulli.ssh_args(probe)
        self.knulli.roms(probe)
        if device_id:
            self.store.run("UPDATE devices SET name=?, host=?, port=?, user=?, roms_path=?, folders=? "
                           "WHERE id=?", (name, host, port, user, roms, json.dumps(folders), device_id))
        else:
            device_id = self.store.insert(
                "INSERT INTO devices(name, kind, host, port, user, roms_path, folders, added_at) "
                "VALUES(?, 'knulli', ?, ?, ?, ?, ?, ?)",
                (name, host, port, user, roms, json.dumps(folders), time.time()))
        return {"id": device_id}

    def delete_device(self, device_id: int) -> None:
        self.store.run("DELETE FROM device_files WHERE device_id=?", (device_id,))
        self.store.run("DELETE FROM transfers WHERE device_id=?", (device_id,))
        self.store.run("DELETE FROM devices WHERE id=?", (device_id,))

    def _device(self, device_id: int) -> dict:
        d = self.store.one("SELECT * FROM devices WHERE id=?", (device_id,))
        if not d:
            raise KeyError(device_id)
        return d

    def probe_device(self, device_id: int):
        d = self._device(device_id)

        def work(job):
            try:
                st = self.knulli.probe(d)
                st["online"] = True
                self.store.run("UPDATE devices SET seen_at=?, status=? WHERE id=?",
                               (time.time(), json.dumps(st), device_id))
            except devices.DeviceError as e:
                st = {"online": False, "error": str(e)}
                self.store.run("UPDATE devices SET status=? WHERE id=?", (json.dumps(st), device_id))
            return st
        return self.jobs.submit("device", f"probe:{device_id}", f"Checking {d['name']}", work)

    def scan_device(self, device_id: int):
        d = self._device(device_id)

        def work(job):
            files = self.knulli.scan(d)
            rows = []
            for f in files:
                sid = systems.canonical(f["folder"])
                if sid:
                    rows.append((device_id, sid, f["path"], f["size"], f["folder"]))
            with self.store._write_lock, self.store.connect() as db:
                db.execute("DELETE FROM device_files WHERE device_id=?", (device_id,))
                db.executemany("INSERT OR REPLACE INTO device_files(device_id, system, path, size, folder) "
                               "VALUES(?,?,?,?,?)", rows)
            devices.link_files(self.store, device_id)
            self.store.run("UPDATE devices SET scanned_at=?, seen_at=? WHERE id=?",
                           (time.time(), time.time(), device_id))
            return {"files": len(rows)}
        return self.jobs.submit("device", f"scan:{device_id}", f"Looking at {d['name']}", work)

    def send(self, key: str, device_id: int) -> dict:
        d = self._device(device_id)
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            raise KeyError(key)
        tid = self.store.insert(
            "INSERT INTO transfers(device_id, game_key, state, created_at, updated_at) "
            "VALUES(?,?, 'queued', ?, ?)", (device_id, key, time.time(), time.time()))
        self._queue_transfer(tid)
        return {"id": tid, "device": d["name"]}

    def _fail_transfer(self, tid: int, why: str) -> None:
        self.store.run("UPDATE transfers SET state='failed', detail=?, updated_at=? WHERE id=?",
                       (why, time.time(), tid))

    def _queue_transfer(self, tid: int):
        t = self.store.one("SELECT * FROM transfers WHERE id=?", (tid,))
        if not t:
            return None
        try:
            d = self._device(t["device_id"])
        except KeyError:
            return self._fail_transfer(tid, "The device was removed.")
        g = self.store.one("SELECT * FROM games WHERE key=?", (t["game_key"],))
        lib = self.config.library(g["library"]) if g else None
        if not g or not lib:
            return self._fail_transfer(tid, "The game is no longer in the library.")

        def work(job):
            self.store.run("UPDATE transfers SET state='sending', detail='', updated_at=? WHERE id=?",
                           (time.time(), tid))

            def progress(done, total):
                job.progress = f"{done * 100 // max(total, 1)}%"
                if done == total or done % (1 << 20) < 65536:
                    self.store.run("UPDATE transfers SET bytes=?, detail=?, updated_at=? WHERE id=?",
                                   (done, job.progress, time.time(), tid))
            try:
                sent = self.knulli.send(d, g, lib.path, progress=progress, stop=job.stop)
            except devices.Offline as e:
                self.store.run("UPDATE transfers SET state='waiting', detail=?, updated_at=? WHERE id=?",
                               (f"Waiting for {d['name']} to come online ({e})", time.time(), tid))
                return {"waiting": True}
            except devices.Cancelled:
                # Stopped from the jobs list too, not only through cancel_transfer.
                self.store.run("UPDATE transfers SET state='failed', detail='Cancelled', updated_at=? "
                               "WHERE id=? AND state IN ('queued','waiting','sending')",
                               (time.time(), tid))
                return {"cancelled": True}
            except devices.DeviceError as e:
                self._fail_transfer(tid, str(e))
                self.notify(f"Could not send **{_md(g['name'])}** to **{_md(d['name'])}**: {_md(str(e))}")
                raise
            except Exception as e:  # a missing ssh, an unreadable file: never leave it "sending"
                self._fail_transfer(tid, f"{type(e).__name__}: {e}")
                self.notify(f"Could not send **{_md(g['name'])}** to **{_md(d['name'])}**: {type(e).__name__}")
                raise
            folder = devices.folder_for(d, g["system"], g["folder"])
            self.store.run("INSERT OR REPLACE INTO device_files(device_id, system, path, size, game_key, folder) "
                           "VALUES(?,?,?,?,?,?)", (d["id"], systems.canonical(folder) or g["system"],
                                                   g["path"], g["size"], g["key"], folder))
            self.store.run("UPDATE transfers SET state='done', bytes=?, detail='', updated_at=? WHERE id=?",
                           (sent, time.time(), tid))
            self.notify(f"**{_md(g['name'])}** ({systems.display(g['system'])}) is on **{_md(d['name'])}**.")
            return {"sent": sent}
        return self.jobs.submit("device", f"transfer:{tid}", f"Sending {g['name']} to {d['name']}", work)

    def retry_waiting(self):
        for t in self.store.all("SELECT id FROM transfers WHERE state IN ('waiting', 'queued')"):
            self._queue_transfer(t["id"])

    def remove_from_device(self, key: str, device_id: int) -> object:
        d = self._device(device_id)
        f = self.store.one("SELECT * FROM device_files WHERE device_id=? AND game_key=?",
                           (device_id, key))
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not f or not g:
            raise KeyError(key)

        def work(job):
            lib = self.config.library(g["library"])
            parts = library.referenced(lib.path / g["folder"], g["path"]) if lib else []
            self.knulli.remove(d, g["system"], g["folder"], f["path"], device_folder=f["folder"],
                               parts=parts)
            self.store.run("DELETE FROM device_files WHERE device_id=? AND game_key=?", (device_id, key))
            return {"removed": f["path"]}
        return self.jobs.submit("device", f"remove:{device_id}:{key}",
                                f"Removing {g['name']} from {d['name']}", work)

    def cancel_transfer(self, tid: int) -> None:
        for j in self.jobs.list():
            if j["name"] == f"transfer:{tid}" and j["state"] in ("queued", "running"):
                self.jobs.cancel(j["id"])
        self.store.run("UPDATE transfers SET state='failed', detail='Cancelled', updated_at=? "
                       "WHERE id=? AND state IN ('queued','waiting','sending')", (time.time(), tid))

    def transfers(self) -> list[dict]:
        return self.store.all(
            """SELECT t.*, d.name AS device, g.name AS game FROM transfers t
               JOIN devices d ON d.id=t.device_id LEFT JOIN games g ON g.key=t.game_key
               ORDER BY t.id DESC LIMIT 50""")

    # -- notifications --------------------------------------------------------------------------

    def notify(self, message: str) -> None:
        url = self.store.setting("discord")
        if not url:
            return
        body = json.dumps({"content": message[:1900], "username": "Liner Notes",
                           "allowed_mentions": {"parse": []}}).encode()
        req = urllib.request.Request(url, data=body, headers={
            "Content-Type": "application/json", "User-Agent": "LinerNotes"})
        try:
            urllib.request.urlopen(req, timeout=10).close()
        except OSError as e:
            self.store.log("discord", f"Discord post failed: {e}")

    # -- schedule ---------------------------------------------------------------------------

    def start_schedule(self):
        threading.Thread(target=self._schedule, daemon=True, name="schedule").start()

    def _schedule(self):
        last_scan = 0.0
        last_retry = 0.0
        if not self.store.one("SELECT 1 AS x FROM games LIMIT 1"):
            self.scan_library()
            last_scan = time.time()
        self._last = {"scan": last_scan, "retry": last_retry}
        while not self._stop.wait(60):
            try:
                self._tick()
            except Exception as e:  # the schedule must outlive any one bad pass
                self.store.log("schedule", f"Scheduled work failed: {type(e).__name__}: {e}")

    def _tick(self) -> None:
        # Times live on self, so a pass that fails half way still counts.
        hours = int(self.store.setting("auto_library_hours", 6))
        now = time.time()
        if hours and now - self._last["scan"] > hours * 3600 and not self.jobs.busy("library"):
            self._last["scan"] = now
            self.scan_library()
            if self.store.setting("auto_history", True) and self.contact() \
                    and not self.jobs.busy("wiki"):
                try:
                    self.sync_history()
                except wclient.ContactMissing:
                    pass
        if now - self._last["retry"] > 300:
            self._last["retry"] = now
            if self.store.one("SELECT 1 AS x FROM transfers WHERE state='waiting' LIMIT 1"):
                self.retry_waiting()

    def stop(self):
        self._stop.set()


def _md(text: str) -> str:
    """Text safe to drop into a Discord message: no markdown, no links."""
    import re
    text = re.sub(r"([\\*_~`|>#\[\]()<:-])", r"\\\1", str(text))
    return text.replace("://", ":\u2060//")[:200]


def _first_sentences(html_text: str, n: int) -> str:
    import html as _html
    import re
    text = _html.unescape(re.sub(r"<[^>]+>", "", html_text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", text)
    return " ".join(parts[:n])[:420]
