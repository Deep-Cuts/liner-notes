"""SQLite storage: the library, the history cache, devices and jobs.

One file under the data directory. Each call borrows a connection for itself
(``Store.connect``), so the web server's threads and the background workers
never use one at the same time. WAL mode lets readers work while a sync writes.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from . import match

# Search over known_names by trigram, kept in step by triggers. Left out where SQLite has no
# FTS5 trigram tokenizer (before 3.34): search then matches whole words only.
TRIGRAM = """
CREATE VIRTUAL TABLE IF NOT EXISTS known_fts USING fts5(
    search, content='known_names', content_rowid='id', tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS known_names_ai AFTER INSERT ON known_names BEGIN
    INSERT INTO known_fts(rowid, search) VALUES (new.id, new.search);
END;
CREATE TRIGGER IF NOT EXISTS known_names_ad AFTER DELETE ON known_names BEGIN
    INSERT INTO known_fts(known_fts, rowid, search) VALUES ('delete', old.id, old.search);
END;
CREATE TRIGGER IF NOT EXISTS known_names_au AFTER UPDATE OF search ON known_names BEGIN
    INSERT INTO known_fts(known_fts, rowid, search) VALUES ('delete', old.id, old.search);
    INSERT INTO known_fts(rowid, search) VALUES (new.id, new.search);
END;
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    key TEXT PRIMARY KEY,            -- '<library>/<system folder>/<path>'
    library TEXT NOT NULL,
    folder TEXT NOT NULL,            -- the system folder as it is on disk
    system TEXT NOT NULL,            -- canonical system id
    path TEXT NOT NULL,              -- relative to the system folder
    name TEXT NOT NULL,
    sort_name TEXT NOT NULL,
    description TEXT DEFAULT '',
    released TEXT DEFAULT '',        -- YYYY-MM-DD, YYYY-MM or YYYY
    year INTEGER,
    developer TEXT DEFAULT '',
    publisher TEXT DEFAULT '',
    genre TEXT DEFAULT '',
    players TEXT DEFAULT '',
    cover TEXT DEFAULT '',           -- library-relative image paths
    screenshots TEXT DEFAULT '[]',
    size INTEGER DEFAULT 0,
    mtime REAL DEFAULT 0,
    hidden INTEGER DEFAULT 0,
    added_at REAL NOT NULL,
    seen_at REAL NOT NULL            -- the scan that last found something new about it
);
CREATE INDEX IF NOT EXISTS games_system ON games(system, sort_name);
CREATE INDEX IF NOT EXISTS games_added ON games(added_at);
CREATE INDEX IF NOT EXISTS games_year ON games(year);

CREATE TABLE IF NOT EXISTS matches (
    key TEXT PRIMARY KEY,            -- games.key
    qid TEXT,                        -- NULL: no Wikidata item
    method TEXT NOT NULL,            -- title, dump (its file is a verified dump: dumps.chosen), pinned, none
    score REAL DEFAULT 0,
    candidates TEXT DEFAULT '[]',    -- near misses, for the picker
    matched_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS matches_qid ON matches(qid);

CREATE TABLE IF NOT EXISTS catalog (
    system TEXT NOT NULL,
    qid TEXT NOT NULL,
    label TEXT NOT NULL,
    aliases TEXT DEFAULT '[]',
    year INTEGER,
    enwiki TEXT,
    links INTEGER DEFAULT 0,         -- how many Wikipedias write about it
    kind TEXT DEFAULT '',            -- homebrew, hack, bootleg, unreleased, accessory, or ''
    released TEXT DEFAULT '',        -- YYYY-MM-DD of the first release, when known to the day; or ''
    others TEXT DEFAULT '[]',        -- its names in other languages, in Latin letters, and romanized
    places TEXT DEFAULT '',          -- where it was released, Wikidata ids ("Q17 Q49"); '' unknown
    dumped INTEGER,                  -- what the dumps say (dumps.link): 1 dumped, 2 only on a compilation,
                                     -- 0 no known dump; NULL the system's dumps not trusted or not read
    fixed TEXT DEFAULT '{}',         -- what corrections replaced, as the source gave it (corrections.py):
                                     -- {"label": ..., "year": ..., "kind": ...}; '{}' nothing corrected
    PRIMARY KEY (system, qid)
);
-- The best known first, for the spotlight's archive (spotlight.archive_games).
CREATE INDEX IF NOT EXISTS catalog_links ON catalog(links, qid);
-- A year's best-known games, and the games a year's article names (years.py).
CREATE INDEX IF NOT EXISTS catalog_year ON catalog(year, links);
CREATE INDEX IF NOT EXISTS catalog_enwiki ON catalog(enwiki);
-- A cover from libretro-thumbnails for a catalogue game (boxart.py).
CREATE TABLE IF NOT EXISTS boxart (
    system TEXT NOT NULL,
    qid TEXT NOT NULL,
    repo TEXT NOT NULL,
    name TEXT NOT NULL,
    japan INTEGER DEFAULT 0,         -- every release of it was in Japan or elsewhere in Asia
    PRIMARY KEY (system, qid)
);
-- The covers a game had in each part of the world, when they differ (boxart.py): the best
-- libretro name with (Japan), (USA) or (Europe) among its regions.
CREATE TABLE IF NOT EXISTS boxart_regions (
    system TEXT NOT NULL,
    qid TEXT NOT NULL,
    region TEXT NOT NULL,            -- Japan, USA or Europe
    repo TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (system, qid, region)
);
-- A picture from libretro-thumbnails for a library game that has none of its own (art.py).
CREATE TABLE IF NOT EXISTS art (
    key TEXT NOT NULL,               -- games.key
    kind TEXT NOT NULL,              -- box, title or snap
    file TEXT,                       -- under data/art; NULL: libretro had none under any name tried
    via TEXT DEFAULT '',             -- the Wikidata item's picture name ("repo/name") when tried
    tried_at REAL NOT NULL,
    retry_at REAL NOT NULL DEFAULT 0,  -- without a file: not asked for again before this
    tries INTEGER DEFAULT 0,         -- failures in a row that won't pass, for the backoff
    error TEXT DEFAULT '',           -- why the last try failed; '' for a plain miss
    PRIMARY KEY (key, kind)
);
CREATE TABLE IF NOT EXISTS boxart_state (
    system TEXT PRIMARY KEY,
    fetched_at REAL NOT NULL,
    count INTEGER NOT NULL
);
-- Which picture names libretro-thumbnails has (boxart.indexed), from a pressing's index: names
-- only, each link to another file resolved. Where a repository's names are here, its tree is never
-- listed and a name it lacks is never asked for (boxart.refresh, art.get).
CREATE TABLE IF NOT EXISTS art_names (
    repo TEXT NOT NULL,              -- a libretro-thumbnails repository (boxart.REPOS)
    kind TEXT NOT NULL,              -- box, title or snap (art.KINDS)
    name TEXT NOT NULL,              -- 'Tetris (World).png'
    target TEXT DEFAULT '',          -- the file a link leads to, in the same folder; '' a file of its own
    PRIMARY KEY (repo, kind, name)
);
CREATE TABLE IF NOT EXISTS art_names_state (
    repo TEXT PRIMARY KEY,
    read_at REAL NOT NULL,           -- when the pressing read the repository's trees
    count INTEGER DEFAULT 0
);
-- Which rows came from a pressing (pressing.merge_file), so a row the index withdraws is deleted
-- only while it is still the pressing's: a first-hand read that replaces it changes its mark.
CREATE TABLE IF NOT EXISTS pressed (
    kind TEXT NOT NULL,              -- article (by title), item (by qid), catalog or dumps (by system)
    key TEXT NOT NULL,
    tag TEXT NOT NULL,               -- the pressing it came from ('2027-01')
    mark REAL NOT NULL,              -- what it wrote: an article's revid, an item's fetched_at, a read time
    PRIMARY KEY (kind, key)
);
-- When each game's page was last opened: a game someone looks at has its
-- article read early (history.reading_order).
CREATE TABLE IF NOT EXISTS opened (
    key TEXT PRIMARY KEY,            -- games.key
    at REAL NOT NULL
);
-- Games you told Discover you don't want ("Not interested"). A game only the dump lists know is
-- named by its system and one of its dumps' sha1, under the key '<system>:<sha1>' in qid, so the
-- column never holds NULL (which would make every `qid NOT IN` here false).
CREATE TABLE IF NOT EXISTS not_interested (
    qid TEXT PRIMARY KEY,
    at REAL NOT NULL,
    system TEXT,                     -- a dump-only game's (dumps.py), else NULL
    sha1 TEXT
);
-- Hidden gems (gems.py): English Wikipedia's video game articles that speak of a cult following,
-- from one search a month. Discover's band draws from those that map to catalogue games.
CREATE TABLE IF NOT EXISTS gems (
    title TEXT PRIMARY KEY,          -- the article's title, as the search gave it
    snippet TEXT DEFAULT '',         -- the search's snippet, as it came (searchmatch spans and all)
    fetched REAL NOT NULL,           -- when the search last found it
    why TEXT,                        -- the sentence that says why it counts; '' none; NULL not looked for
    why_rev INTEGER,                 -- the article revision `why` was taken from
    warmed REAL,                     -- when its article and pictures were last fetched ahead
    shown REAL                       -- when Discover last showed it
);
-- Each game's rank crest (1-5) and stamp on its system (ranking.py), rebuilt by rerank().
CREATE TABLE IF NOT EXISTS ranks (
    system TEXT NOT NULL,
    qid TEXT NOT NULL,
    score REAL NOT NULL,
    rank INTEGER NOT NULL,
    stamp TEXT,                      -- infamous, remake, port, import, cult, or NULL
    rank_reason TEXT DEFAULT '',
    stamp_reason TEXT DEFAULT '',
    PRIMARY KEY (system, qid)
);
-- Stamps chosen by hand: '' takes a game's stamp away.
CREATE TABLE IF NOT EXISTS stamp_overrides (
    system TEXT NOT NULL,
    qid TEXT NOT NULL,
    stamp TEXT NOT NULL,
    at REAL NOT NULL,
    PRIMARY KEY (system, qid)
);
CREATE TABLE IF NOT EXISTS catalog_state (
    system TEXT PRIMARY KEY,
    fetched_at REAL NOT NULL,
    count INTEGER NOT NULL,
    reread INTEGER DEFAULT 0         -- 1: read it again at the next sync, for a new column
);

CREATE TABLE IF NOT EXISTS items (
    qid TEXT PRIMARY KEY,
    label TEXT,
    description TEXT,
    enwiki TEXT,
    facts TEXT DEFAULT '{}',         -- {property: [{id, label, date?}]}
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS wiki_failures (
    kind TEXT NOT NULL,          -- 'article' or 'catalog'
    key TEXT NOT NULL,           -- article title or system id
    tries INTEGER NOT NULL,
    retry_at REAL NOT NULL,
    error TEXT,
    PRIMARY KEY (kind, key)
);
CREATE TABLE IF NOT EXISTS labels (
    qid TEXT PRIMARY KEY,
    label TEXT,
    enwiki TEXT,
    fetched_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS articles (
    title TEXT PRIMARY KEY,          -- English Wikipedia title
    revid INTEGER,
    lead TEXT DEFAULT '',
    sections TEXT DEFAULT '[]',      -- [{title, level, html}]
    words INTEGER DEFAULT 0,
    fetched_at REAL NOT NULL,
    checked_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS cartridge (
    key TEXT PRIMARY KEY,
    size INTEGER,
    mtime REAL,
    crc32 TEXT,
    sha1 TEXT,
    facts TEXT DEFAULT '{}'
);

-- What a stored article names that a page tells by: "technique:mode7" (techniques.py).
CREATE TABLE IF NOT EXISTS article_tags (
    title TEXT NOT NULL,             -- the article, in articles
    tag TEXT NOT NULL,
    PRIMARY KEY (title, tag)
);
CREATE INDEX IF NOT EXISTS article_tags_tag ON article_tags(tag);
-- A game's article from its title (techniques.py).
CREATE INDEX IF NOT EXISTS items_enwiki ON items(enwiki);

-- Each studio that made games of yours as its Wikidata item tells its lineage (studios.py).
CREATE TABLE IF NOT EXISTS studios (
    qid TEXT PRIMARY KEY,
    label TEXT,
    enwiki TEXT,
    facts TEXT DEFAULT '{}',         -- founded, closed, founders, place, owners, grew_from, became
    fetched_at REAL NOT NULL
);

-- Each machine on the shelf as Wikidata and its Wikipedia article describe it (machines.py).
CREATE TABLE IF NOT EXISTS machines (
    system TEXT PRIMARY KEY,
    qid TEXT,
    enwiki TEXT,                     -- its article's title, stored in articles
    facts TEXT DEFAULT '{}',         -- maker, cpu, sold, price, ended, follows, followed
    infobox TEXT DEFAULT '[]',       -- [[label, text]] from the article's infobox
    fetched_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'knulli',
    host TEXT NOT NULL,
    port INTEGER NOT NULL DEFAULT 22,
    user TEXT NOT NULL DEFAULT 'root',
    roms_path TEXT NOT NULL DEFAULT '/userdata/roms',
    folders TEXT DEFAULT '{}',       -- system id -> folder name overrides
    notes TEXT DEFAULT '',
    added_at REAL NOT NULL,
    seen_at REAL,
    scanned_at REAL,
    status TEXT DEFAULT '',
    password TEXT DEFAULT '',        -- only for devices that can't use the key
    profile TEXT DEFAULT '{}'        -- what it has (needs.py): {"model": id} or a custom description
);
-- What MAME and Wikipedia say games need (needs.py): MAME by machine name, Wikipedia by article title.
CREATE TABLE IF NOT EXISTS needs_found (
    source TEXT NOT NULL,            -- mame or wikipedia
    subject TEXT NOT NULL,           -- a MAME machine name or an English Wikipedia title
    need TEXT NOT NULL,
    level TEXT NOT NULL,             -- required or optional
    PRIMARY KEY (source, subject, need)
);
-- A game's needs set by hand: level 'none' clears one a source gave.
CREATE TABLE IF NOT EXISTS need_overrides (
    key TEXT NOT NULL,               -- games.key
    need TEXT NOT NULL,
    level TEXT NOT NULL,             -- required, optional or none
    at REAL NOT NULL,
    PRIMARY KEY (key, need)
);

CREATE TABLE IF NOT EXISTS device_files (
    device_id INTEGER NOT NULL,
    system TEXT NOT NULL,
    path TEXT NOT NULL,              -- relative to the device's system folder
    size INTEGER,
    folder TEXT NOT NULL DEFAULT '', -- that folder's name on the device
    game_key TEXT,                   -- the library game it is, when known
    root TEXT DEFAULT '',            -- '' in the device's ROM folder, else another card's (/media/X/roms)
    PRIMARY KEY (device_id, system, folder, path)
);
CREATE INDEX IF NOT EXISTS device_files_game ON device_files(game_key);

CREATE TABLE IF NOT EXISTS transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL,
    game_key TEXT NOT NULL,
    state TEXT NOT NULL,             -- queued, sending, done, failed, waiting
    detail TEXT DEFAULT '',
    bytes INTEGER DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    system TEXT NOT NULL,
    title TEXT NOT NULL,
    qid TEXT,                        -- the Wikidata game asked for, when known
    sha1 TEXT,                       -- else one of its dumps', for a game only the dump lists know
    state TEXT NOT NULL,             -- wanted, done, or a state a plugin claims (failed, cancelled: before 2026-12-13)
    detail TEXT DEFAULT '',
    progress REAL DEFAULT 0,         -- how far a plugin working on it has got
    device_id INTEGER,               -- send it here once it is in the library
    game_key TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- The IGDB game each library game is (igdb.py), when IGDB is set up.
CREATE TABLE IF NOT EXISTS igdb (
    key TEXT PRIMARY KEY,            -- games.key
    game INTEGER,                    -- IGDB's id; NULL: none found
    how TEXT NOT NULL,               -- wikidata (its IGDB id) or name (matched on the platform's list)
    via TEXT,                        -- for how wikidata: the IGDB id the item named (since 2026-12-16)
    score REAL DEFAULT 0,
    data TEXT DEFAULT '{}',          -- the game as IGDB gave it: cover, screenshots, summary, credits
    tried_at REAL NOT NULL
);

-- What a write into the library had to go on for each game (gamelists.py): looked at again only
-- when that changes.
CREATE TABLE IF NOT EXISTS written (
    key TEXT PRIMARY KEY,            -- games.key
    sig TEXT NOT NULL,
    wrote TEXT NOT NULL DEFAULT '{}', -- the text it wrote: {tag: {"text", "qid" or "igdb": its source}}
    -- The pictures it wrote, by name in the system folder: {name: {"from": "igdb", "libretro" or
    -- "frame", what of it, "hash": the sha1 of the bytes written}}.
    pictures TEXT NOT NULL DEFAULT '{}',
    at REAL NOT NULL
);

-- The name of every game a followed system had, and the catalogue games no name joined (names.py),
-- for search: the names of the games its verified dump lists hold where they are read (dumps.names),
-- else libretro-database's (its rdb).
CREATE TABLE IF NOT EXISTS known_names (
    id INTEGER PRIMARY KEY,
    system TEXT NOT NULL,
    key TEXT NOT NULL,               -- names.name_key of the title
    title TEXT NOT NULL,
    search TEXT NOT NULL,            -- the title's words (and its catalogue game's aliases), normalised
    year INTEGER,
    developer TEXT DEFAULT '',
    publisher TEXT DEFAULT '',
    genre TEXT DEFAULT '',
    source TEXT NOT NULL,            -- 'libretro' (a system's names, either way) or 'wikidata'
    qid TEXT,                        -- the catalogue game it is, once joined (names.link)
    langs TEXT DEFAULT '',           -- languages it was sold in, from its dumps' tags ("en,ja"); '' unknown
    fan_langs TEXT DEFAULT '',       -- languages only fan translations give it
    chip TEXT DEFAULT '',            -- the enhancement chip on its board ("Super FX"), '' for none
    size INTEGER,                    -- the size of most of its dumps, in bytes
    title_id INTEGER,                -- the game (titles.id) a name from the dump lists is one of; else NULL
    UNIQUE (system, key)
);
CREATE INDEX IF NOT EXISTS known_names_qid ON known_names(qid);
CREATE TABLE IF NOT EXISTS known_state (
    system TEXT PRIMARY KEY,
    fetched_at REAL NOT NULL,        -- when libretro-database's file was read
    count INTEGER DEFAULT 0,
    linked_at REAL DEFAULT 0         -- when the names were last joined to the catalogue
);

-- Every verified dump of a followed console's or handheld's games, from No-Intro's and Redump's
-- lists (dumps.py), and the games they are: docs/design/dump-backed-catalogue.md.
CREATE TABLE IF NOT EXISTS dumps (
    system TEXT NOT NULL,
    sha1 TEXT NOT NULL,              -- a disc's is its first track's
    name TEXT NOT NULL,              -- the DAT's name: 'Ashura (Japan)'
    crc32 TEXT,
    size INTEGER,
    serial TEXT DEFAULT '',          -- Redump and PSP: 'SLUS-20062'
    region TEXT DEFAULT '',          -- 'USA, Europe'
    langs TEXT DEFAULT '',           -- as names.languages reads the name ('en,ja')
    flags TEXT DEFAULT '',           -- unl aftermarket pirate proto beta demo addon (dumps.flags)
    source TEXT NOT NULL,            -- no-intro, redump
    title INTEGER NOT NULL,          -- titles.id
    grp TEXT,                        -- the clone group its lists give it (titles.grp), which a correction
                                     -- may move it out of (corrections.apply_groups)
    PRIMARY KEY (system, sha1)
);
CREATE INDEX IF NOT EXISTS dumps_title ON dumps(title);
CREATE INDEX IF NOT EXISTS dumps_crc ON dumps(crc32, size);
CREATE INDEX IF NOT EXISTS dumps_serial ON dumps(serial) WHERE serial != '';
-- One game per system: a clone group of its dumps.
CREATE TABLE IF NOT EXISTS titles (
    id INTEGER PRIMARY KEY,
    system TEXT NOT NULL,
    grp TEXT NOT NULL,               -- clones.Groups.group's key
    name TEXT NOT NULL,              -- the best dump's title: World, USA, Europe, then the rest
    sort_name TEXT NOT NULL,
    year INTEGER,                    -- the earliest the rdb gives for any of its dumps
    month INTEGER,
    developer TEXT DEFAULT '',
    publisher TEXT DEFAULT '',
    genre TEXT DEFAULT '',
    kind TEXT DEFAULT '',            -- '' sold; proto, demo, not_game, compilation, pirate, aftermarket, unlicensed
    qid TEXT,                        -- the Wikidata game it is, once joined
    work_qid TEXT,                   -- a broader item for the same game on this system
    how TEXT DEFAULT '',             -- how it joined: label, alias, other, main, parts, correction
    seen_at REAL NOT NULL,           -- when it was first read
    gone_at REAL,                    -- when it left the lists: kept, not offered
    fixed TEXT DEFAULT '{}',         -- what corrections replaced, as the lists gave it, and the marks
                                     -- "merged" and "apart" (corrections.apply_groups, apply_titles)
    UNIQUE (system, grp)
);
CREATE INDEX IF NOT EXISTS titles_qid ON titles(qid);
CREATE INDEX IF NOT EXISTS titles_work ON titles(work_qid) WHERE work_qid IS NOT NULL;  -- owning by title (app.OWNED_SQL)
-- The games on a compilation dump, as Retool's clone lists name them, and the Wikidata game each
-- is once joined (dumps.link).
CREATE TABLE IF NOT EXISTS title_parts (
    title INTEGER NOT NULL,          -- the compilation's titles.id
    name TEXT NOT NULL,              -- a game on it, as the clone list names it: 'King of Fighters 2000, The'
    qid TEXT,                        -- that game's Wikidata item, once joined
    PRIMARY KEY (title, name)
);
CREATE INDEX IF NOT EXISTS title_parts_qid ON title_parts(qid);
-- Library files that are copies of one game (copies.py), worked out again whenever names or matches
-- change; a game with no copy has no row.
CREATE TABLE IF NOT EXISTS copies (
    key TEXT PRIMARY KEY,            -- games.key
    system TEXT NOT NULL,
    grp TEXT NOT NULL,               -- the key of the copy shown for them all
    rank INTEGER NOT NULL,           -- 0 the one shown
    box TEXT DEFAULT ''              -- the copy whose library cover the ones without show
);
CREATE INDEX IF NOT EXISTS copies_grp ON copies(grp, rank);
-- The numbered disks of a collection (series.py), by TOSEC's names.
CREATE TABLE IF NOT EXISTS series (
    key TEXT PRIMARY KEY,            -- games.key
    system TEXT NOT NULL,
    name TEXT NOT NULL,              -- the collection: 'C64CD''96'
    place INTEGER NOT NULL,          -- in order of its disks
    lead TEXT NOT NULL               -- the disk whose card stands for them all; '' for one a game's card has
);
CREATE INDEX IF NOT EXISTS series_name ON series(system, name);
-- The files of a computer game that is a folder of them (a tape, a disk, a snapshot of it), each by
-- its hash (app._folder_facts). The cartridge table's sha1 is one of these.
CREATE TABLE IF NOT EXISTS folder_files (
    key TEXT NOT NULL,               -- games.key
    place INTEGER NOT NULL,          -- in order of which stands for the game, 0 first
    path TEXT NOT NULL,              -- inside the game's folder
    sha1 TEXT NOT NULL,
    PRIMARY KEY (key, place)
);
-- What is inside a Commodore disk image, or what a loose file is (pieces.py), as of its size and date.
CREATE TABLE IF NOT EXISTS image_files (
    key TEXT PRIMARY KEY,            -- games.key
    size INTEGER,
    mtime REAL,
    reading INTEGER NOT NULL,        -- pieces.VERSION it was read by
    name TEXT DEFAULT '',            -- a loose file's Commodore name: 'SPRITES/K'
    load INTEGER,                    -- and the address it loads at
    sha BLOB,                        -- and the first 8 bytes of its sha1, its container's header left out
    inside BLOB                      -- for an image: of each file in it, the same and its size in 3 bytes, end to end
);
-- Loose files that are pieces of a game whose disk is here (pieces.py).
CREATE TABLE IF NOT EXISTS pieces (
    key TEXT PRIMARY KEY,            -- games.key
    system TEXT NOT NULL,
    home TEXT NOT NULL               -- the disk it is from: games.key
);
CREATE INDEX IF NOT EXISTS pieces_home ON pieces(home);
-- What TOSEC's lists call the library's files, by their hash (tosec.py): only files that are here.
CREATE TABLE IF NOT EXISTS file_names (
    system TEXT NOT NULL,
    sha1 TEXT NOT NULL,
    name TEXT NOT NULL,              -- the title: 'The Last Ninja Remix'
    kind TEXT DEFAULT '',            -- '' a game; else its list: collections, compilations, demos, applications...
    listed TEXT NOT NULL,            -- TOSEC's own file name, whole
    year INTEGER,
    publisher TEXT DEFAULT '',
    part TEXT DEFAULT '',            -- 'Side B'; '' for the first disk or the only one
    front TEXT DEFAULT '',           -- a later disk's first one here: the sha1 its title screen comes from
    PRIMARY KEY (system, sha1)
);
CREATE TABLE IF NOT EXISTS dump_state (
    system TEXT PRIMARY KEY,
    fetched_at REAL NOT NULL,        -- when its lists were last read (fetched, or grouped again)
    files TEXT DEFAULT '{}',         -- {path: GitHub blob sha} as last fetched
    count INTEGER DEFAULT 0,
    linked_at REAL DEFAULT 0         -- when its titles were last joined to the catalogue
);

-- Storage cards (storage.py): known by the id in the label file Liner Notes writes on each.
CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,             -- from the card's .liner-notes-card
    name TEXT NOT NULL,
    hue INTEGER DEFAULT 214,         -- its colour on the page
    capacity INTEGER DEFAULT 0,      -- bytes, as printed on the card
    device_id INTEGER,               -- filled for: the device whose profile decides its plan
    seen_at REAL,                    -- when it was last read, and through what
    seen_by TEXT DEFAULT '',         -- browser or server
    seen_where TEXT DEFAULT '',      -- the browser's name, or the handheld it sat in
    filled_at REAL,
    filled_where TEXT DEFAULT '',
    games INTEGER DEFAULT 0,         -- as of the last read or fill
    missing INTEGER DEFAULT 0,
    gone INTEGER DEFAULT 0,
    created_at REAL
);
-- What was on a card when last read or filled, relative to its top folder.
CREATE TABLE IF NOT EXISTS card_files (
    card TEXT NOT NULL,
    path TEXT NOT NULL,
    size INTEGER,
    PRIMARY KEY (card, path)
);

-- What someone said Liner Notes has wrong about a game, applied over the sources at the end of every
-- write that reads them again (corrections.py; docs/design/corrections.md).
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,            -- 'yours' or 'shared'
    system TEXT NOT NULL,
    kind TEXT NOT NULL,              -- not_on, kind, name, year (is, same, apart: dumps, to come)
    subject TEXT NOT NULL,           -- 'Q7798922' or 'sha1:<40 hex>'
    value TEXT NOT NULL DEFAULT '',  -- a kind, a name or a year; '' for not_on
    aside INTEGER DEFAULT 0,         -- yours only: 1 sets aside the shared row with the same kind and subject
    evidence TEXT DEFAULT '',        -- a link, or the facts read from your copy
    ref TEXT DEFAULT '',             -- shared only: the issue it came from ('#12')
    at REAL NOT NULL,                -- when it was made (shared: the day it was added to the list)
    state TEXT DEFAULT '',           -- '' applies; agrees (the sources say so now); waiting (its game not read)
    UNIQUE (source, system, kind, subject)
);
CREATE INDEX IF NOT EXISTS corrections_subject ON corrections(system, subject);

CREATE TABLE IF NOT EXISTS adult (
    kind TEXT NOT NULL,
    system TEXT NOT NULL,
    id TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (kind, system, id)
);
CREATE INDEX IF NOT EXISTS adult_id ON adult(kind, id);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL
);
"""


MMAP_BYTES = 512 * 1024 * 1024  # the most of the database read through memory mapping
WAL_BYTES = 64 * 1024 * 1024  # what the write-ahead log is cut back to after a large write
IDLE = 8  # connections kept open for the next call
READERS, STRETCH = 4, 1 << 20  # who reads the database ahead, and how much of it at a time


class Store:
    frames: Path | None = None  # the data folder's frames, for whoever marks the adult games again (adult.rebuild)

    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._memory = None
        self._write_lock = threading.RLock()
        self._idle: list[sqlite3.Connection] = []
        self._idle_lock = threading.Lock()
        self._closed = False
        self.used = time.monotonic()  # when a connection was last asked for
        self._ahead: tuple[tuple, int] | None = None  # the file read ahead, and its handle
        self._readers: list[threading.Thread] = []
        if self.path == ":memory:":
            self._memory = sqlite3.connect(":memory:", check_same_thread=False)
            self._memory.row_factory = sqlite3.Row
            self._memory.create_function("searchable", 1, match.searchable, deterministic=True)
        with self.connect() as db:
            regions = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'boxart_regions'").fetchone()
            cols = {r[1] for r in db.execute("PRAGMA table_info(catalog)")}
            if cols and "links" not in cols:  # before SCHEMA, whose index is on links
                db.execute("ALTER TABLE catalog ADD COLUMN links INTEGER DEFAULT 0")
                db.execute("ALTER TABLE catalog ADD COLUMN kind TEXT DEFAULT ''")
                # Read every catalogue again at the next history sync, for the new columns.
                db.execute("UPDATE catalog_state SET fetched_at = 0")
            db.executescript(SCHEMA)
            if not regions:
                # The covers around the world come from the names already listed: list them again
                # at the next sync (boxart.refresh), one request a system.
                db.execute("UPDATE boxart_state SET fetched_at = 0")
            cols = {r[1] for r in db.execute("PRAGMA table_info(device_files)")}
            if "folder" not in cols:
                db.execute("ALTER TABLE device_files ADD COLUMN folder TEXT")
            if "root" not in cols:
                db.execute("ALTER TABLE device_files ADD COLUMN root TEXT DEFAULT ''")
            if not any(r[1] == "folder" and r[5] for r in db.execute("PRAGMA table_info(device_files)")):
                # A name in two folders of one system (mame and naomi) is two games.
                table = SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS device_files"):].split(";", 1)[0]
                db.execute("DROP TABLE IF EXISTS device_files_new")
                db.execute(table.replace("device_files", "device_files_new", 1))
                db.execute("INSERT OR IGNORE INTO device_files_new(device_id, system, path, size, folder, game_key, root) "
                           "SELECT device_id, system, path, size, COALESCE(folder, ''), game_key, COALESCE(root, '') "
                           "FROM device_files")
                db.execute("DROP TABLE device_files")
                db.execute("ALTER TABLE device_files_new RENAME TO device_files")
                db.execute("CREATE INDEX IF NOT EXISTS device_files_game ON device_files(game_key)")
            cols = {r[1] for r in db.execute("PRAGMA table_info(catalog)")}
            if "reread" not in {r[1] for r in db.execute("PRAGMA table_info(catalog_state)")}:
                db.execute("ALTER TABLE catalog_state ADD COLUMN reread INTEGER DEFAULT 0")
            if "released" not in cols:
                # Read every catalogue again at the next history sync, once, for
                # the release days: the sync asks for them one system at a time,
                # at its usual pace. reread leaves fetched_at alone, so box art
                # (boxart.refresh) doesn't list every system's pictures again.
                # The UPDATE comes first: it opens the transaction, so the new
                # column and the marking are committed together or not at all.
                db.execute("UPDATE catalog_state SET reread = 1")
                db.execute("ALTER TABLE catalog ADD COLUMN released TEXT DEFAULT ''")
            if "others" not in cols:
                # Read every catalogue again, once, as for the release days: libretro-database's
                # names are joined by them (names.link), once each system's is read.
                db.execute("UPDATE catalog_state SET reread = 1")
                db.execute("ALTER TABLE catalog ADD COLUMN others TEXT DEFAULT '[]'")
                db.execute("ALTER TABLE catalog ADD COLUMN places TEXT DEFAULT ''")
            if "dumped" not in {r[1] for r in db.execute("PRAGMA table_info(catalog)")}:
                # NULL is "as before" until a system's dumps are joined (dumps.link): nothing to read again.
                db.execute("ALTER TABLE catalog ADD COLUMN dumped INTEGER")
            if "fixed" not in {r[1] for r in db.execute("PRAGMA table_info(catalog)")}:
                # '{}' is "nothing corrected": nothing to read again.
                db.execute("ALTER TABLE catalog ADD COLUMN fixed TEXT DEFAULT '{}'")
            if "langs" not in {r[1] for r in db.execute("PRAGMA table_info(known_names)")}:
                # Their languages come from reading the names again (names.settle).
                db.execute("ALTER TABLE known_names ADD COLUMN langs TEXT DEFAULT ''")
                db.execute("ALTER TABLE known_names ADD COLUMN fan_langs TEXT DEFAULT ''")
            if "chip" not in {r[1] for r in db.execute("PRAGMA table_info(known_names)")}:
                # The two systems libretro lists enhancement chips for are read again once when there
                # is no library, for Inside the cartridge (bands.py); a library reads its headers, and
                # its names take the chips at their monthly reading.
                db.execute("UPDATE known_state SET fetched_at = 0 WHERE system IN ('snes', 'megadrive') "
                           "AND NOT EXISTS (SELECT 1 FROM games WHERE hidden = 0)")
                db.execute("ALTER TABLE known_names ADD COLUMN chip TEXT DEFAULT ''")
                db.execute("ALTER TABLE known_names ADD COLUMN size INTEGER")
            if "title_id" not in {r[1] for r in db.execute("PRAGMA table_info(known_names)")}:
                # Filled when each system's names are read again (names.READING).
                db.execute("ALTER TABLE known_names ADD COLUMN title_id INTEGER")
            if "sha1" not in {r[1] for r in db.execute("PRAGMA table_info(not_interested)")}:
                db.execute("ALTER TABLE not_interested ADD COLUMN system TEXT")
                db.execute("ALTER TABLE not_interested ADD COLUMN sha1 TEXT")
            if "sha1" not in {r[1] for r in db.execute("PRAGMA table_info(requests)")}:
                db.execute("ALTER TABLE requests ADD COLUMN sha1 TEXT")
            cols = {r[1] for r in db.execute("PRAGMA table_info(devices)")}
            if "password" not in cols:
                db.execute("ALTER TABLE devices ADD COLUMN password TEXT DEFAULT ''")
            if "profile" not in cols:
                db.execute("ALTER TABLE devices ADD COLUMN profile TEXT DEFAULT '{}'")
            if "grp" not in {r[1] for r in db.execute("PRAGMA table_info(dumps)")}:
                # No correction moved a dump yet, so each is in its own group's game.
                db.execute("ALTER TABLE dumps ADD COLUMN grp TEXT")
                db.execute("UPDATE dumps SET grp = (SELECT t.grp FROM titles t WHERE t.id = dumps.title)")
            if "wrote" not in {r[1] for r in db.execute("PRAGMA table_info(written)")}:
                # What was written before is unknown: gamelists.adopt finds the descriptions it can.
                db.execute("ALTER TABLE written ADD COLUMN wrote TEXT NOT NULL DEFAULT '{}'")
            if "pictures" not in {r[1] for r in db.execute("PRAGMA table_info(written)")}:
                # The pictures written before were not recorded: they stay the library's.
                db.execute("ALTER TABLE written ADD COLUMN pictures TEXT NOT NULL DEFAULT '{}'")
            if "via" not in {r[1] for r in db.execute("PRAGMA table_info(igdb)")}:
                # The IGDB id a match by Wikidata's came through wasn't kept: igdb.stale_matches takes
                # the matched game's own for those.
                db.execute("ALTER TABLE igdb ADD COLUMN via TEXT")
            if "fixed" not in {r[1] for r in db.execute("PRAGMA table_info(titles)")}:
                db.execute("ALTER TABLE titles ADD COLUMN fixed TEXT DEFAULT '{}'")
            self.trigram = _trigram(db)

    @contextlib.contextmanager
    def connect(self):
        if self._memory is not None:
            with self._write_lock:
                yield self._memory
                self._memory.commit()
            return
        db = self._borrow()
        try:
            yield db
            db.commit()
        except BaseException:
            db.close()  # what it had not committed is undone
            raise
        self._give_back(db)

    def _borrow(self) -> sqlite3.Connection:
        """A connection nobody else is using. They are kept open between calls: opening one reads the
        whole schema again (0.4 ms, and Discover asks hundreds of small questions), and closing the
        last one writes the log back into the database and deletes it, a disk wait on every write."""
        self.used = time.monotonic()
        with self._idle_lock:
            if self._idle:
                return self._idle.pop()
        db = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        try:
            db.row_factory = sqlite3.Row
            db.create_function("searchable", 1, match.searchable, deterministic=True)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(f"PRAGMA journal_size_limit={WAL_BYTES}")
            db.execute("PRAGMA foreign_keys=ON")
            # Read pages straight from the operating system's cache: on a NAS's ZFS, reading each
            # one with a system call made Discover's queries four times slower (2026-12-14).
            db.execute(f"PRAGMA mmap_size={MMAP_BYTES}")
        except BaseException:
            db.close()
            raise
        return db

    def _give_back(self, db: sqlite3.Connection) -> None:
        with self._idle_lock:
            if not self._closed and len(self._idle) < IDLE:
                self._idle.append(db)
                return
        db.close()

    def rest(self) -> None:
        """Close the connections kept open, until the next call: the database is then one whole file,
        with no log beside it, as a copy of it made or put back while the server runs expects."""
        with self._idle_lock:
            idle, self._idle = self._idle, []
        for db in idle:
            db.close()

    def read_ahead(self) -> list[threading.Thread]:
        """Read the whole database, a few stretches at once, so that the operating system has it in
        memory. After a quiet spell on a busy NAS its pages are only on the disks, and a query asks
        for them one by one: Discover took 15 s to open, where four readers have all of it in 2
        (2026-12-30). Left alone where it would fill much of this computer's memory, and while the
        last read still runs."""
        if any(r.is_alive() for r in self._readers):
            return self._readers
        try:
            st = os.stat(self.path)
            if st.st_size * 4 > os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"):
                return []
            with self._idle_lock:
                # One handle, kept: closing any on this file would drop the locks SQLite holds on it.
                if not self._ahead or self._ahead[0] != (st.st_dev, st.st_ino):
                    self._ahead = ((st.st_dev, st.st_ino), os.open(self.path, os.O_RDONLY))
                fd, pread = self._ahead[1], os.pread
        except (AttributeError, OSError, ValueError):  # a system without these, or a database in memory
            return []

        def read(start: int, end: int) -> None:
            with contextlib.suppress(OSError):
                for at in range(start, end, STRETCH):
                    pread(fd, STRETCH, at)
        part = st.st_size // READERS + 1
        readers = [threading.Thread(target=read, args=(n * part, (n + 1) * part), daemon=True) for n in range(READERS)]
        for r in readers:
            r.start()
        self._readers = readers
        return readers

    def close(self) -> None:
        """Keep no connection open from here on. A call after this one still works, with one of its own."""
        self._closed = True
        self.rest()
        with self._idle_lock:
            ahead, self._ahead = self._ahead, None
        if ahead:
            os.close(ahead[1])

    def __del__(self):
        if hasattr(self, "_idle_lock"):
            self.close()

    # -- small helpers ----------------------------------------------------

    def all(self, sql: str, args=()) -> list[dict]:
        with self.connect() as db:
            return [dict(r) for r in db.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        with self.connect() as db:
            r = db.execute(sql, args).fetchone()
            return dict(r) if r else None

    def run(self, sql: str, args=()) -> int:
        """Execute one statement; returns the number of rows it changed."""
        with self._write_lock, self.connect() as db:
            return db.execute(sql, args).rowcount

    def insert(self, sql: str, args=()) -> int:
        """Execute one INSERT; returns the new row's id."""
        with self._write_lock, self.connect() as db:
            return db.execute(sql, args).lastrowid

    def many(self, sql: str, rows) -> None:
        with self._write_lock, self.connect() as db:
            db.executemany(sql, rows)

    # -- settings ---------------------------------------------------------

    def setting(self, key: str, default=None):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        if not r:
            return default
        try:
            return json.loads(r["value"])
        except (TypeError, ValueError):
            return default

    def set_setting(self, key: str, value) -> None:
        self.run("INSERT INTO settings(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value)))

    # -- events -----------------------------------------------------------

    def log(self, kind: str, message: str) -> None:
        self.insert("INSERT INTO events(at, kind, message) VALUES(?, ?, ?)",
                 (time.time(), kind, message[:2000]))
        self.run("DELETE FROM events WHERE id <= (SELECT MAX(id) FROM events) - 2000")

    def events(self, limit: int = 100) -> list[dict]:
        return self.all("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))


def _trigram(db) -> bool:
    """Make the trigram index over known_names, filled from what is there, if this SQLite can."""
    have = db.execute("SELECT 1 FROM sqlite_master WHERE name='known_fts'").fetchone()
    if have:
        return True
    try:
        db.executescript(TRIGRAM)
    except sqlite3.OperationalError:
        return False
    db.execute("INSERT INTO known_fts(known_fts) VALUES ('rebuild')")
    return True
