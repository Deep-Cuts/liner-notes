"""The machines: each system on your shelf as Wikidata and Wikipedia describe it, and the stories the
Systems page and each system's page tell from that (the Family tree, The engineers, One chip many
machines, Rivals, the machine's sleeve, What the carts carried and Under the hood).

The reader (``read``) runs in the background, like the history sync: each system's Wikidata item
(maker, CPU, units sold, launch price, end of production, lineage) and its Wikipedia article with
its infobox kept, and the articles of the engineers below. Everything else here reads the database
only, never the network.

Wikidata names almost nobody who designed a machine, so the engineers are a short list kept by hand,
each line taken from the person's Wikipedia article. The CPU families and the rivalries are kept by
hand too: Wikidata's chip items rarely say what family they belong to.
"""

from __future__ import annotations

import datetime
import json
import re
import time

from . import adult, bands, copies, follow, history, spotlight, systems
from .wiki import client as wclient

REFRESH = 30 * 86400  # a machine's item and article are read again after this long
READER = 2  # what the reader keeps; a machine read by an older reader is read again
LIFE_SHARE = 0.97  # the share of a catalogue that marks the end of a machine's life when none is known
LANES_ALONE = "Other makers"  # makers with one machine share a lane in the Family tree
USD = "Q4917"

# -- kept by hand -----------------------------------------------------------------------------

# Hardware engineers, each with the machines (system, year, part, what they did there) their
# Wikipedia article credits them with. The article's opening is shown beside them once read.
ENGINEERS = (
    {"qid": "Q724175", "name": "Jay Miner", "title": "Jay Miner", "role": "Integrated circuit designer",
     "machines": (("atari2600", 1977, "TIA", "Designed its graphics and sound chip"),
                  ("atari800", 1979, "ANTIC and CTIA", "Designed its graphics chips"),
                  ("amiga", 1985, "The custom chipset", "Led the design: \"the father of the Amiga\""))},
    {"qid": "Q366261", "name": "Gunpei Yokoi", "title": "Gunpei Yokoi", "role": "Toy maker and game designer",
     "machines": (("gameandwatch", 1980, "", "Its original designer"),
                  ("gb", 1989, "", "Its original designer"),
                  ("virtualboy", 1995, "", "His last major product at Nintendo"))},
    {"qid": "Q529990", "name": "Satoru Okada", "title": "Satoru Okada", "role": "Engineer, Nintendo's handhelds",
     "machines": (("gb", 1989, "", "Created the original Game Boy"),
                  ("gbc", 1998, "", "Led the handheld division that made it"),
                  ("gba", 2001, "", "Led the handheld division that made it"),
                  ("nds", 2004, "", "Led the handheld division that made it"))},
    {"qid": "Q587416", "name": "Masayuki Uemura", "title": "Masayuki Uemura", "role": "Engineer",
     "machines": (("nes", 1983, "", "Lead architect of the Family Computer"),
                  ("snes", 1990, "", "Lead architect of the Super Famicom"))},
    {"qid": "Q557018", "name": "Ken Kutaragi", "title": "Ken Kutaragi", "role": "Engineer, \"the father of the PlayStation\"",
     "machines": (("snes", 1990, "S-SMP", "Designed its sound processor"),
                  ("psx", 1994, "Graphics chip", "Oversaw the console and designed its graphics chip"),
                  ("ps2", 2000, "", "Oversaw its development"),
                  ("psp", 2004, "", "Oversaw its development"),
                  ("ps3", 2006, "", "Oversaw its development"))},
    {"qid": "Q483382", "name": "Steve Wozniak", "title": "Steve Wozniak", "role": "Electrical engineer",
     "machines": (("apple2", 1977, "", "Its primary designer"),)},
    {"qid": "Q7323718", "name": "Richard Altwasser", "title": "Richard Altwasser", "role": "Engineer",
     "machines": (("zxspectrum", 1982, "", "Designed its hardware"),)},
    {"qid": "Q3321160", "name": "Rick Dickinson", "title": "Rick Dickinson", "role": "Industrial designer",
     "machines": (("zxspectrum", 1982, "Rubber keyboard", "Designed its case and rubber keyboard"),)},
    {"qid": "Q93039", "name": "RJ Mical", "title": "RJ Mical", "role": "Programmer and hardware designer",
     "machines": (("amiga", 1985, "Intuition", "Wrote its user interface and helped design its hardware"),
                  ("lynx", 1989, "", "Co-designed it with Dave Needle"))},
    {"qid": "Q21063729", "name": "Dave Needle", "title": "Dave Needle", "role": "Computer engineer",
     "machines": (("amiga", 1985, "Custom chips", "Co-chief architect, a designer of its custom chips"),
                  ("lynx", 1989, "", "Co-invented it"))},
    {"qid": "Q6249074", "name": "Bob Yannes", "title": "Bob Yannes", "role": "Electronic engineer",
     "machines": (("c64", 1982, "SID", "Designed its sound chip"),)},
    {"qid": "Q1850459", "name": "Shiraz Shivji", "title": "Shiraz Shivji", "role": "Engineer",
     "machines": (("c64", 1982, "", "One of the engineers who developed it"),
                  ("atarist", 1985, "", "Its primary designer"))},
    {"qid": "Q6775054", "name": "Martin Brennan", "title": "Martin Brennan (engineer)", "role": "Computer engineer",
     "machines": (("jaguar", 1993, "", "Developed it at Atari"),)},
)

# CPU families: each system's own chip, as its article names it. Only chips that are the family's
# own design or a licensed version of it count; a look-alike (the Game Boy's Sharp SM83) does not.
CHIPS = (
    {"id": "6502", "name": "MOS 6502", "year": 1975, "maker": "MOS Technology",
     "line": "Chuck Peddle's team at MOS Technology sold it for $25, less than a sixth of the price of "
             "Motorola's 6800 and Intel's 8080. Bill Mensch, on that team, later designed the 65C02 and the 16-bit 65C816.",
     "members": {"atari2600": "MOS 6507", "nes": "Ricoh 2A03", "fds": "Ricoh 2A03", "atari5200": "MOS 6502C",
                 "atari7800": "Atari SALLY", "atari800": "MOS 6502", "apple2": "MOS 6502", "c64": "MOS 6510",
                 "lynx": "WDC 65C02", "pcengine": "Hudson HuC6280", "snes": "Ricoh 5A22 (a 65C816)"}},
    {"id": "z80", "name": "Zilog Z80", "year": 1976, "maker": "Zilog",
     "line": "Federico Faggin conceived it at Zilog, the company he co-founded, as a chip that could run Intel 8080 "
             "programs; Masatoshi Shima designed it under him.",
     "members": {"sg1000": "NEC µPD780C", "mastersystem": "Zilog Z80", "gamegear": "Zilog Z80",
                 "colecovision": "Zilog Z80", "zxspectrum": "Zilog Z80A", "amstradcpc": "Zilog Z80A",
                 "msx": "Zilog Z80", "samcoupe": "Zilog Z80B", "megadrive": "Zilog Z80, for sound",
                 "neogeo": "Zilog Z80, for sound"}},
    {"id": "68000", "name": "Motorola 68000", "year": 1979, "maker": "Motorola",
     "line": "A 16/32-bit processor: 32-bit registers on a 16-bit bus. It ran the Macintosh, the Amiga, the Atari ST "
             "and most of the arcade boards of the late 1980s.",
     "members": {"megadrive": "Motorola 68000", "segacd": "Motorola 68000", "amiga": "Motorola 68000",
                 "atarist": "Motorola 68000", "neogeo": "Motorola 68000", "macintosh": "Motorola 68000",
                 "jaguar": "Motorola 68000, beside its own chips"}},
    {"id": "mips", "name": "MIPS", "year": 1985, "maker": "MIPS Computer Systems",
     "line": "A RISC design from Stanford's research, built into workstations first and then into Sony's and "
             "Nintendo's 3D consoles.",
     "members": {"psx": "MIPS R3000A", "n64": "NEC VR4300", "ps2": "Emotion Engine (R5900)", "psp": "Allegrex (R4000)"}},
    {"id": "superh", "name": "Hitachi SuperH", "year": 1992, "maker": "Hitachi",
     "line": "Hitachi's RISC family of the early 1990s. Sega used two at once in the Saturn and the 32X.",
     "members": {"sega32x": "Two SH-2", "saturn": "Two SH-2", "dreamcast": "SH-4"}},
    {"id": "arm", "name": "ARM", "year": 1985, "maker": "Acorn Computers",
     "line": "Sophie Wilson and Steve Furber designed it at Acorn in Cambridge. Licensed to other chip makers "
             "rather than sold, it ran Nintendo's handhelds from the Game Boy Advance on, and then the phones.",
     "members": {"gba": "ARM7TDMI", "nds": "ARM946E-S and ARM7TDMI", "3ds": "ARM11 MPCore",
                 "vita": "ARM Cortex-A9 MPCore"}},
    {"id": "powerpc", "name": "PowerPC", "year": 1992, "maker": "Apple, IBM and Motorola",
     "line": "The three companies' RISC design for the 1990s. IBM went on to make the cores of a whole console "
             "generation: the Wii, the Xbox 360 and the PlayStation 3 all ran on PowerPC.",
     "members": {"gamecube": "IBM Gekko", "wii": "IBM Broadway", "wiiu": "IBM Espresso",
                 "xbox360": "IBM Xenon", "ps3": "Cell's PowerPC core (PPE)"}},
)

# Machines that fought for the same shelf at the same time.
RIVALRIES = (
    {"name": "The second generation", "years": "1977 to 1982",
     "members": ("atari2600", "intellivision", "odyssey2", "colecovision", "atari5200", "vectrex")},
    {"name": "Home computers", "years": "1982 to 1984", "members": ("zxspectrum", "c64", "amstradcpc", "msx", "atari800")},
    {"name": "The 8-bit consoles", "years": "1983 to 1986", "members": ("nes", "mastersystem", "atari7800", "sg1000")},
    {"name": "The 16-bit war", "years": "1987 to 1990", "members": ("megadrive", "snes", "pcengine", "neogeo")},
    {"name": "Handhelds", "years": "1989 and 1990", "members": ("gb", "lynx", "gamegear")},
    {"name": "16-bit computers", "years": "1985", "members": ("amiga", "atarist")},
    {"name": "The 3D generation", "years": "1993 to 1996", "members": ("psx", "saturn", "n64", "jaguar")},
    {"name": "Colour handhelds", "years": "1998 to 2000", "members": ("gbc", "ngpc", "wonderswan", "wonderswancolor")},
    {"name": "The sixth generation", "years": "1998 to 2001", "members": ("dreamcast", "ps2", "gamecube", "xbox")},
    {"name": "Two screens or one", "years": "2004", "members": ("nds", "psp")},
    {"name": "The seventh generation", "years": "2005 and 2006", "members": ("xbox360", "ps3", "wii")},
    {"name": "Handhelds against phones", "years": "2011", "members": ("3ds", "vita")},
)

# Infobox rows Under the hood draws, in the order it draws them, with the names articles use.
HOOD = (("cpu", ("CPU", "System on a chip", "Processor")), ("memory", ("Memory",)),
        ("graphics", ("Graphics", "GPU")), ("sound", ("Sound",)), ("display", ("Display",)),
        ("media", ("Media", "Storage", "Removable storage")), ("power", ("Power",)))


# -- reading --------------------------------------------------------------------------------------

def _quantity(st: dict) -> tuple[float, str] | None:
    v = st.get("mainsnak", {}).get("datavalue", {}).get("value")
    if not isinstance(v, dict) or "amount" not in v:
        return None
    try:
        return float(v["amount"]), str(v.get("unit", "")).rsplit("/", 1)[-1]
    except ValueError:
        return None


def facts_of(ent: dict) -> dict:
    """What the Family tree and the sleeve need from a machine's Wikidata item: ids for maker,
    developer, CPU, follows and followed by; units sold (the preferred figure, else the largest);
    the launch price in US dollars; the end of production (the latest date given)."""
    from .wiki import wikidata
    claims = ent.get("claims") or {}
    out: dict = {}
    for prop, key in (("P176", "maker"), ("P178", "developer"), ("P880", "cpu"), ("P155", "follows"), ("P156", "followed")):
        ids = []
        for st in claims.get(prop, []):
            v = st.get("mainsnak", {}).get("datavalue", {}).get("value")
            if st.get("rank") != "deprecated" and isinstance(v, dict) and v.get("id"):
                ids.append(v["id"])
        if ids:
            out[key] = list(dict.fromkeys(ids))
    sold = [(st.get("rank") == "preferred", q[0]) for st in claims.get("P2664", []) if (q := _quantity(st))]
    if sold:
        out["sold"] = max(sold)[1]
    # The launch price: the dollar price dated earliest (later ones are price cuts), else the first.
    usd = []
    for n, st in enumerate(claims.get("P2284", [])):
        q = _quantity(st)
        if q and q[1] == USD and st.get("rank") != "deprecated":
            when = [wikidata._time(x.get("datavalue", {}).get("value")) for x in (st.get("qualifiers") or {}).get("P585", [])]
            usd.append((min([w for w in when if w] or ["9999"]), n, q[0]))
    if usd:
        out["price"] = min(usd)[2]
    ends = [wikidata._time(st.get("mainsnak", {}).get("datavalue", {}).get("value")) for st in claims.get("P2669", [])]
    ends = [e for e in ends if e]
    if ends:
        out["ended"] = max(ends)
    return out


def shelf_systems(store) -> list[str]:
    """The systems you follow (follow.py): those on your shelf and those picked to explore, oldest first."""
    return follow.followed(store)


def due(store, now: float | None = None) -> list[str]:
    """The machines on your shelf (not the arcade, which is no one machine) never read, or not for
    REFRESH."""
    now = time.time() if now is None else now
    read = {r["system"]: r["fetched_at"] for r in store.all(
        "SELECT system, fetched_at FROM machines WHERE json_extract(facts, '$.reader') = ?", (READER,))}
    return [s for s in shelf_systems(store) if systems.get(s).platforms and systems.get(s).kind != "arcade"
            and now - read.get(s, 0) > REFRESH]


def _read_one(store, client, sid: str) -> None:
    from .wiki import wikidata, wikipedia
    qid = systems.get(sid).platforms[0]
    ent = wikidata.entities(client, [qid]).get(qid) or {}
    facts = facts_of(ent)
    refs = sorted({q for v in facts.values() if isinstance(v, list) for q in v})  # the names it points at
    if refs:
        now = time.time()
        labels = wikidata.entities(client, refs, props="labels|sitelinks")
        store.many("INSERT OR REPLACE INTO labels(qid, label, enwiki, fetched_at) VALUES(?,?,?,?)",
                   [(q, wikidata._label(e), ((e.get("sitelinks") or {}).get("enwiki") or {}).get("title"), now)
                    for q, e in labels.items()])
    title = ((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title")
    box: list = []
    if title:
        doc = wikipedia.fetch(client, title, with_infobox=True)
        history.save_article(store, title, doc)
        box = doc.get("infobox") or []
    store.run("""INSERT OR REPLACE INTO machines(system, qid, enwiki, facts, infobox, fetched_at)
                 VALUES(?,?,?,?,?,?)""", (sid, qid, title, json.dumps({**facts, "reader": READER}),
                                          json.dumps(box, ensure_ascii=False), time.time()))


def read(store, client, stop=None, progress=None) -> dict:
    """Read the machines that are due: each one's Wikidata item, the names it points at, and its
    Wikipedia article with the infobox; then the articles of the engineers of your machines that
    are missing. Returns ``{machines, people}``, how many of each were read."""
    from .wiki import wikipedia
    todo = due(store)
    done = 0
    for sid in todo:
        if stop is not None and stop.is_set():
            break
        if history.failed_recently(store, "machine", sid):
            continue
        if progress:
            progress(f"Reading the {systems.display(sid)}")
        try:
            _read_one(store, client, sid)
        except (wclient.Unavailable, wclient.Stopped):
            raise
        except Exception as e:  # this machine waits out the backoff; the rest go on
            history.record_failure(store, "machine", sid, e)
            continue
        done += 1
    mine = set(shelf_systems(store))
    have = {r["title"] for r in store.all("SELECT title FROM articles")}
    people = 0
    for e in ENGINEERS:
        if stop is not None and stop.is_set():
            break
        if e["title"] in have or not any(m[0] in mine for m in e["machines"]) \
                or history.failed_recently(store, "article", e["title"]):
            continue
        if progress:
            progress(f"Reading about {e['name']}")
        try:
            history.save_article(store, e["title"], wikipedia.fetch(client, e["title"]))
        except (wclient.Unavailable, wclient.Stopped):
            raise
        except Exception as err:
            history.record_failure(store, "article", e["title"], err)
            continue
        people += 1
    return {"machines": done, "people": people}


# -- what is stored ---------------------------------------------------------------------------

def _machines(store) -> dict[str, dict]:
    out = {}
    for r in store.all("SELECT * FROM machines"):
        try:
            facts, box = json.loads(r["facts"] or "{}"), json.loads(r["infobox"] or "[]")
        except ValueError:
            facts, box = {}, []
        out[r["system"]] = {"facts": facts, "infobox": [tuple(x) for x in box if len(x) == 2], "enwiki": r["enwiki"]}
    # A later machine counted with an earlier one of its maker (the Game Boy Color in the Game Boy's
    # 118.69 million) carries the same figure: it stays with the earlier machine only.
    def figure(m):  # Wikidata's, else the infobox's
        return m["facts"].get("sold") or _millions(_box(m, "Units sold", "Units shipped"))
    figures = {sid: round(figure(m) or 0, -3) for sid, m in out.items()}
    for sid, m in out.items():
        sold, s = figures[sid], systems.get(sid)
        if sold and s and any(o != sid and systems.get(o) and systems.get(o).maker == s.maker
                              and systems.get(o).year < s.year and figures[o] == sold for o in out):
            m["facts"] = {**{k: v for k, v in m["facts"].items() if k != "sold"}, "shared": True}
    return out


def _labels(store, qids) -> dict[str, str]:
    qids = list(set(qids))
    if not qids:
        return {}
    marks = ",".join("?" * len(qids))
    return {r["qid"]: r["label"] for r in store.all(f"SELECT qid, label FROM labels WHERE qid IN ({marks})", qids) if r["label"]}


def _shelf_counts(store) -> dict[str, int]:
    """Your games per system: those the shelf shows (copies.shown_sql), or with no library the games read so far for each system
    you follow (follow.games_sql), so the stories have something to count."""
    if follow.has_library(store):
        return {r["system"]: r["n"] for r in store.all("SELECT g.system, COUNT(*) AS n FROM games g WHERE g.hidden = 0"
                                                           + copies.shown_sql(store) + adult.game_sql(store, "g")
                                                           + " GROUP BY g.system")}
    sql, args = follow.games_sql(store)
    hide = "" if not adult.hiding(store) else (
        " WHERE NOT EXISTS (SELECT 1 FROM adult a WHERE a.kind = 'qid' AND a.system = o.system AND a.id = o.qid)"
    )
    return {r["system"]: r["n"] for r in store.all(
        f"SELECT o.system, COUNT(DISTINCT o.qid) AS n FROM ({sql}) o{hide} GROUP BY o.system", args)}


def _box(m: dict | None, *names: str) -> str:
    for label, text in (m or {}).get("infobox", []):
        if label in names:
            return text
    return ""


def _year(text: str) -> int | None:
    years = [int(y) for y in re.findall(r"\b(19[5-9]\d|20[0-4]\d)\b", text or "")]
    return max(years) if years else None


def _millions(text: str) -> float | None:
    m = re.search(r"([\d.,]+)\s*million", text or "")
    try:
        return float(m.group(1).replace(",", "")) * 1e6 if m else None
    except ValueError:
        return None


def _usd(text: str) -> float | None:
    m = re.search(r"US\$\s?([\d,]+(?:\.\d+)?)", text or "")
    return float(m.group(1).replace(",", "")) if m else None


def _catalogue_end(store, sid: str) -> int | None:
    """The year by which LIFE_SHARE of the catalogue's games had come out: the end of a machine's
    life when no source says when it was made last, without the stray homebrew of later years."""
    rows = store.all(f"""SELECT c.year, COUNT(*) AS n FROM catalog c WHERE c.system = ? AND COALESCE(c.kind, '') = ''
                         AND c.dumped IS NOT 0 AND c.year IS NOT NULL{adult.catalog_sql(store, "c")}
                         GROUP BY c.year ORDER BY c.year""", (sid,))
    total, seen = sum(r["n"] for r in rows), 0
    for r in rows:
        seen += r["n"]
        if seen >= total * LIFE_SHARE:
            return min(r["year"], datetime.date.today().year)
    return None


def summary(store, sid: str, m: dict | None = None, labels: dict | None = None) -> dict:
    """One machine as the bands show it: ``{system, name, short, maker, kind, start, end, sold,
    price, cpu, follows, followed}``. Wikidata first, the article's infobox where Wikidata has
    nothing; ``end`` is the last catalogue year when neither says production stopped."""
    s = systems.get(sid)
    m = m if m is not None else _machines(store).get(sid)
    f = (m or {}).get("facts", {})
    labels = labels if labels is not None else _labels(store, [q for k in ("maker", "cpu") for q in f.get(k, [])])
    end = int(f["ended"][:4]) if f.get("ended") else _year(_box(m, "Discontinued"))
    if not end:
        end = _catalogue_end(store, sid) or s.year
    platform = {q: x.id for x in systems.SYSTEMS for q in x.platforms[:1]}
    chip = next((c["members"][sid] for c in CHIPS if sid in c["members"]), "")
    return {"system": sid, "name": s.name, "short": systems.short(sid), "maker": s.maker, "kind": s.kind,
            "start": s.year, "end": max(end, s.year),
            "sold": f.get("sold") or (None if f.get("shared") else _millions(_box(m, "Units sold", "Units shipped"))),
            "price": f.get("price") or _usd(_box(m, "Introductory price", "Launch price")),
            "cpu": chip or ", ".join(labels[q] for q in f.get("cpu", []) if q in labels) or _box(m, "CPU"),
            "follows": [platform[q] for q in f.get("follows", []) if q in platform],
            "followed": [platform[q] for q in f.get("followed", []) if q in platform]}


# -- the Systems page -------------------------------------------------------------------------

def tree(store) -> dict:
    """The Family tree: every machine on your shelf (not the arcade) by maker, oldest first, with
    its summary and its games on your shelf. Makers with one machine share a lane, and computers
    have their own. ``{lanes: [{name, machines}], start, end, games}``."""
    counts = _shelf_counts(store)
    ms = _machines(store)
    labels = _labels(store, [q for m in ms.values() for k in ("maker", "cpu") for q in m["facts"].get(k, [])])
    rows = [{**summary(store, s, ms.get(s), labels), "games": counts.get(s, 0)}
            for s in shelf_systems(store) if systems.get(s).kind != "arcade"]
    def lane(r):
        return "Computers" if r["kind"] == "computer" else r["maker"]
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(lane(r), []).append(r)
    lanes, alone = [], []
    for name, machines in by.items():
        (alone.extend(machines) if len(machines) == 1 and name != "Computers" else lanes.append({"name": name, "machines": machines}))
    if alone:
        lanes.append({"name": LANES_ALONE, "machines": sorted(alone, key=lambda r: r["start"])})
    computers = [l for l in lanes if l["name"] == "Computers"]
    lanes = sorted((l for l in lanes if l["name"] not in ("Computers", LANES_ALONE)),
                   key=lambda l: (-sum(r["games"] for r in l["machines"]), l["name"])) \
        + [l for l in lanes if l["name"] == LANES_ALONE] + computers
    return {"lanes": lanes, "start": min((r["start"] for r in rows), default=None),
            "end": max((r["end"] for r in rows), default=None), "games": sum(r["games"] for r in rows)}


def _lead(store, title: str) -> str:
    """The first two sentences of a stored article's opening, '' when it was never read."""
    from . import gems
    a = store.one("SELECT lead FROM articles WHERE title = ?", (title,))
    parts = gems.sentences(gems._plain((a or {}).get("lead") or ""))
    if parts:  # "Gunpei Yokoi (Japanese: ...; 10 September 1941 - ...) was": the name, then the story
        parts[0] = re.sub(r"\s*\([^()]*\)", "", parts[0])
    return " ".join(parts[:2])[:420]


def engineers(store, day: datetime.date) -> list[dict]:
    """The engineers with a machine on your shelf, drawn by how many of your games run on their
    machines, stable for the day: ``{qid, name, role, lead, games, machines: [{system, name, short,
    year, part, what, games, mine}]}``."""
    counts = _shelf_counts(store)
    pool = []
    for e in ENGINEERS:
        games = sum(counts.get(m[0], 0) for m in e["machines"])
        if games:
            pool.append({"qid": e["qid"], "links": games, "e": e})
    out = []
    for p in spotlight.draw(pool, bands._seed("engineers", day))[:bands.CANDIDATES]:
        e = p["e"]
        out.append({"qid": e["qid"], "name": e["name"], "role": e["role"], "lead": _lead(store, e["title"]),
                    "games": p["links"],
                    "machines": [{"system": s, "name": systems.display(s), "short": systems.short(s), "year": y,
                                  "maker": systems.get(s).maker if systems.get(s) else "",
                                  "part": part, "what": what, "games": counts.get(s, 0), "mine": s in counts}
                                 for s, y, part, what in e["machines"]]})
    return out


def chips(store, day: datetime.date) -> list[dict]:
    """CPU families that run two or more of your machines, drawn by how many of your games they
    run: ``{id, name, year, maker, line, games, machines: [{system, name, short, chip, games}]}``."""
    counts = _shelf_counts(store)
    pool = []
    for c in CHIPS:
        mine = [s for s in c["members"] if counts.get(s)]
        if len(mine) >= 2:
            pool.append({"qid": c["id"], "links": sum(counts[s] for s in mine), "c": c, "mine": mine})
    out = []
    for p in spotlight.draw(pool, bands._seed("chips", day))[:bands.CANDIDATES]:
        c = p["c"]
        ms = sorted(p["mine"], key=lambda s: (systems.get(s).year, s))
        out.append({"id": c["id"], "name": c["name"], "year": c["year"], "maker": c["maker"], "line": c["line"],
                    "games": p["links"],
                    "machines": [{"system": s, "name": systems.display(s), "short": systems.short(s),
                                  "maker": systems.get(s).maker, "chip": c["members"][s], "games": counts[s]}
                                 for s in ms]})
    return out


def rivals(store, day: datetime.date) -> list[dict]:
    """Rivalries with two or more of your machines, at least two of them with sales on record,
    drawn by your games among them: ``{name, years, machines: [summary + games]}``, best-selling
    first."""
    counts = _shelf_counts(store)
    ms = _machines(store)
    labels = _labels(store, [q for m in ms.values() for k in ("maker", "cpu") for q in m["facts"].get(k, [])])
    pool = []
    for r in RIVALRIES:
        mine = [s for s in r["members"] if counts.get(s)]
        rows = [{**summary(store, s, ms.get(s), labels), "games": counts[s]} for s in mine]
        if len(mine) >= 2 and sum(1 for x in rows if x["sold"]) >= 2:
            pool.append({"qid": r["name"], "links": sum(counts[s] for s in mine), "r": r,
                         "rows": sorted(rows, key=lambda x: (-(x["sold"] or 0), x["start"]))})
    return [{"name": p["r"]["name"], "years": p["r"]["years"], "machines": p["rows"]}
            for p in spotlight.draw(pool, bands._seed("rivals", day))[:bands.CANDIDATES]]


# -- a system's page --------------------------------------------------------------------------

def life(store, sid: str, until: int | None = None) -> list[dict]:
    """The machine's life: for each year from its first catalogue game (or the year before its
    launch) to its last, or to the year after `until`, the end of its life, the games the catalogue
    lists and those of them on your shelf (with no library, those read so far: follow.games_sql):
    ``[{year, games, mine}]``."""
    if follow.has_library(store):
        yours, args = (f"SELECT m.qid FROM matches m JOIN games g ON g.key = m.key "
                       f"WHERE g.hidden = 0 AND g.system = ?{adult.game_sql(store, 'g')}"), [sid]
    else:
        sql, args = follow.games_sql(store)
        yours, args = f"SELECT qid FROM ({sql}) WHERE system = ?", [*args, sid]
    rows = store.all(f"""SELECT c.year, COUNT(*) AS games,
                                SUM(CASE WHEN c.qid IN ({yours}) THEN 1 ELSE 0 END) AS mine
                         FROM catalog c WHERE c.system = ? AND COALESCE(c.kind, '') = '' AND c.dumped IS NOT 0
                         AND c.year IS NOT NULL{adult.catalog_sql(store, "c")}
                         GROUP BY c.year ORDER BY c.year""", [*args, sid])
    if not rows:
        return []
    s = systems.get(sid)
    first = max(rows[0]["year"], (s.year - 1) if s else rows[0]["year"])
    by = {r["year"]: r for r in rows}
    last = max(r["year"] for r in rows)
    if until:
        last = min(last, until + 1)
    return [{"year": y, "games": (by.get(y) or {}).get("games", 0), "mine": (by.get(y) or {}).get("mine", 0)}
            for y in range(first, last + 1)]


def designers(sid: str) -> list[dict]:
    """The engineers the list credits on this machine: ``[{qid, name, what}]``."""
    return [{"qid": e["qid"], "name": e["name"], "what": what}
            for e in ENGINEERS for s, _y, _p, what in e["machines"] if s == sid]


def carts(store, sid: str) -> dict:
    """What the cartridge headers of your games on this system carry, added up: ``{read, games,
    parts: [{kind, name, count, examples}]}``, ``read`` the headers read so far and ``games`` the
    cartridges among them that carry anything beyond their program. Kinds: chip (a coprocessor),
    battery, extra (a clock, a motor), mapper, save. Examples are your best-known games with it.
    With no library there are no headers to read: ``_listed_carts``."""
    if not follow.has_library(store):
        return _listed_carts(store, sid)
    rows = store.all(f"""SELECT c.facts, g.name, MAX(COALESCE(k.links, 0)) AS links FROM cartridge c
                         JOIN games g ON g.key = c.key LEFT JOIN matches m ON m.key = g.key
                         LEFT JOIN catalog k ON k.qid = m.qid AND k.system = g.system
                         WHERE g.hidden = 0 AND g.system = ?{adult.game_sql(store, "g")} GROUP BY g.key""", (sid,))
    parts: dict[tuple[str, str], list] = {}
    read = carrying = 0
    for r in rows:
        try:
            facts = json.loads(r["facts"] or "{}").get("facts") or []
        except ValueError:
            continue
        if not facts:
            continue
        read += 1
        b = bands.board(facts)
        found = [("chip", b["chip"].split(" (")[0])] if b["chip"] else []
        found += [("battery", "Battery-backed save")] if b["battery"] else []
        found += [("extra", x) for x in b["extras"]]
        found += [("save", b["save"])] if b["save"] and not b["battery"] and not b["save"][0].isdigit() else []
        if found:
            carrying += 1
        found += [("mapper", b["mapper"])] if b["mapper"] else []
        for k in found:
            parts.setdefault(k, []).append((r["links"] or 0, r["name"]))
    order = {"chip": 0, "extra": 1, "battery": 2, "save": 3, "mapper": 4}
    out = [{"kind": k, "name": n, "count": len(gs), "examples": [g for _l, g in sorted(gs, key=lambda x: (-x[0], x[1]))[:3]]}
           for (k, n), gs in parts.items()]
    out.sort(key=lambda p: (order[p["kind"]], -p["count"], p["name"]))
    return {"read": read, "games": carrying, "parts": out}


def _listed_carts(store, sid: str) -> dict:
    """What the carts carried with no library: of the games read so far on this system
    (follow.games_sql), those libretro-database lists (``read``) and the enhancement chips it names
    on their boards (``known_names.chip``, kept only for the SNES and the Mega Drive, with
    boardchips.py's), as ``carts`` adds them up, with ``source`` "libretro" so the page says where
    the boards come from."""
    sql, args = follow.games_sql(store)
    hide = "" if not adult.hiding(store) else (
        " WHERE NOT EXISTS (SELECT 1 FROM adult a WHERE a.kind = 'qid' AND a.system = ? AND a.id = o.qid)"
    )
    extra = [sid] if adult.hiding(store) else []
    rows = store.all(f"""SELECT o.qid, MAX(k.chip) AS chip, MAX(COALESCE(c.links, 0)) AS links, MAX(c.label) AS name
                         FROM (SELECT DISTINCT qid FROM ({sql}) WHERE system = ?) o
                         JOIN known_names k ON k.system = ? AND k.qid = o.qid
                         LEFT JOIN catalog c ON c.qid = o.qid AND c.system = ?
                         {hide}
                         GROUP BY o.qid""", [*args, sid, sid, sid, *extra])
    parts: dict[str, list] = {}
    for r in rows:
        if r["chip"]:
            parts.setdefault(bands.CHIP_NAMES.get(r["chip"], r["chip"]).split(" (")[0], []).append((r["links"], r["name"] or ""))
    out = [{"kind": "chip", "name": n, "count": len(gs), "examples": [g for _l, g in sorted(gs, key=lambda x: (-x[0], x[1]))[:3]]}
           for n, gs in parts.items()]
    out.sort(key=lambda p: (-p["count"], p["name"]))
    return {"read": len(rows), "games": sum(p["count"] for p in out), "parts": out, "source": "libretro"}


def _tidy(text: str) -> str:
    """An infobox value as the board can print it: no "(equivalent to ...)", at most three parts
    and about ninety characters."""
    text = re.sub(r"\s*\((?:equivalent|est\.|approx)[^)]*\)", "", text)
    parts = [p.strip() for p in text.split(";") if p.strip()]
    model = re.compile(r"^(?:Original|Launch|Initial|First|Standard|Model \w+|[A-Z][\w/-]* model)\s*:\s*")
    if parts and model.match(parts[0]):  # "Original: X; Pocket/Light: Y": the machine as it launched
        kept = [model.sub("", parts[0])]
        for p in parts[1:]:
            if re.match(r"^[A-Z][\w /&-]{1,24}:\s", p):
                break
            kept.append(p)
        parts = kept
    out = "; ".join(parts[:3])
    return out if len(out) <= 90 else out[:88].rsplit(" ", 1)[0] + "…"


def hood(store, sid: str) -> list[dict]:
    """Under the hood: the machine's infobox rows the board draws, ``[{part, label, text}]``, in
    HOOD's order; nothing when the article has none of them."""
    m = _machines(store).get(sid)
    out = []
    for part, names in HOOD:
        for label, text in (m or {}).get("infobox", []):
            if label in names and text:
                out.append({"part": part, "label": label, "text": _tidy(text)})
                break
    return out if any(p["part"] in ("cpu", "memory") for p in out) else []


def sleeve(store, sid: str) -> dict | None:
    """The top of a system's page: its summary, the opening of its article, its designers, its
    launch (Launch day's date and place, when known), its life and what its carts carried."""
    if not systems.get(sid):
        return None
    m = _machines(store).get(sid)
    launch = bands.LAUNCHES.get(sid)
    told = summary(store, sid, m)
    return {**told, "lead": _lead(store, m["enwiki"]) if m and m.get("enwiki") else "",
            "read": bool(m), "launch": {"date": launch[0], "place": launch[1]} if launch else None,
            "designers": designers(sid), "life": life(store, sid, told["end"]), "carts": carts(store, sid),
            "hood": hood(store, sid), "names": {x: systems.display(x) for x in told["follows"] + told["followed"]}}
