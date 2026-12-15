"""What a game needs to be played, what a device has, and whether the two fit.

A game's needs are facts about the game alone: a light gun, a keyboard, two screens. They never
depend on a device, so the game page shows them the same whoever owns which handheld. A device
lists what it has (its screens, sticks, a touchscreen) and the systems its chip is too slow for.
Only the send menu and a card fill hold the two side by side (``fit``):

- **fine**: it has everything the game needs.
- **awkward**: something is stood in for. The stick steers a mouse pointer, the face buttons play
  a keypad, an on-screen keyboard types, the D-pad plays a stick; or the chip runs only some of
  the system's games well.
- **no**: something can't be stood in for (a light gun, a second screen, a microphone), or the chip
  can't run the system at all.

Each need is *required* or *optional*. Only required ones count: Lemmings works with the SNES
mouse but plays fine on a pad, while Mario Paint can't be played without one.

Where the facts come from, later ones winning:

1. **The system.** A ColecoVision game starts out needing its keypad, a computer game a keyboard,
   a Nintendo 64 game its stick and C buttons, a DS game both screens and the touchscreen.
2. **MAME** (arcade and Neo Geo). MAME's own list of machines (``-listxml``, in each release as
   ``mame0NNNlx.zip``) names every machine's controls and how its monitor is turned. Looked for
   once a month (one request to GitHub's API) and downloaded only when MAME published a new
   release; a library file's name without its extension is the machine's name. The same reading
   gives the Arcade's and the Neo Geo's games (mame.py).
3. **English Wikipedia's categories** (``CATEGORIES``): the Zapper, Super Scope and SNES mouse each
   have a "-required games" and a "-compatible games" category, which say which is which. Light gun
   games in general, twin-stick shooters and microphone games come from broader categories. A game
   is found by its article's title. Read once a month, about twenty requests.
4. **Your own corrections**, per game: add a need, mark it optional, or clear one a source got wrong.
"""

from __future__ import annotations

import io
import json
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field

from . import boxart, dumps, history, mame, systems
from .wiki import wikipedia
from .wiki.client import Stopped, Unavailable, WikiError

REQUIRED, OPTIONAL, NONE = "required", "optional", "none"
FINE, AWKWARD, NO = "fine", "awkward", "no"
_WORSE = {FINE: 0, AWKWARD: 1, NO: 2}


@dataclass(frozen=True)
class Need:
    id: str
    label: str  # as a chip: "Light gun"
    group: str  # screen or controls
    without: str  # the verdict on a device that lacks it: awkward (stood in for) or no; fine: only said


NEEDS: dict[str, Need] = {n.id: n for n in (
    Need("two_screens", "Two screens", "screen", NO),
    Need("touch", "Touchscreen", "screen", NO),
    Need("vertical", "Vertical screen", "screen", FINE),
    Need("lightgun", "Light gun", "controls", NO),
    Need("mouse", "Mouse", "controls", AWKWARD),
    Need("keyboard", "Keyboard", "controls", AWKWARD),
    Need("keypad", "Number keypad", "controls", AWKWARD),
    Need("paddle", "Paddle, dial or wheel", "controls", AWKWARD),
    Need("trackball", "Trackball", "controls", AWKWARD),
    Need("stick", "Analog stick", "controls", AWKWARD),
    Need("two_sticks", "Two sticks", "controls", AWKWARD),
    Need("c_buttons", "C buttons", "controls", AWKWARD),
    Need("analog_triggers", "Analog triggers or pedals", "controls", AWKWARD),
    Need("mic", "Microphone", "controls", NO),
    Need("motion", "Motion or tilt sensing", "controls", NO),
    Need("special", "Special controller", "controls", NO),
)}

# What a system's games start out needing, before any source speaks about one game.
SYSTEM_NEEDS: dict[str, dict[str, str]] = {
    "n64": {"stick": REQUIRED, "c_buttons": REQUIRED},
    "colecovision": {"keypad": REQUIRED},
    "atari5200": {"keypad": REQUIRED},
    "jaguar": {"keypad": REQUIRED},
    "intellivision": {"keypad": REQUIRED},
    "nds": {"two_screens": REQUIRED, "touch": REQUIRED},
    "3ds": {"two_screens": REQUIRED, "touch": REQUIRED},
}
KEYBOARD_KINDS = ("computer",)  # every computer's games start out needing its keyboard


def system_needs(system_id: str) -> dict[str, str]:
    out = dict(SYSTEM_NEEDS.get(system_id, {}))
    s = systems.get(system_id)
    if s and s.kind in KEYBOARD_KINDS:
        out.setdefault("keyboard", REQUIRED)
    return out


# -- devices --------------------------------------------------------------------------------

@dataclass(frozen=True)
class Model:
    name: str
    sticks: int = 0
    screens: int = 1
    touch: bool = False
    keyboard: bool = False
    mouse: bool = False
    analog_triggers: bool = False
    mic: bool = False
    motion: bool = False
    # Systems the chip can't run (NO) or runs only some games of well (AWKWARD).
    speed: dict[str, str] = field(default_factory=dict)


# The Allwinner H700 in most Knulli handhelds: everything up to the PlayStation runs well, and the
# DS; the Nintendo 64, Dreamcast and PSP only in part; the Saturn and anything newer not at all.
H700 = {"n64": AWKWARD, "dreamcast": AWKWARD, "psp": AWKWARD,
        "saturn": NO, "gamecube": NO, "ps2": NO, "xbox": NO, "wii": NO, "3ds": NO, "vita": NO,
        "ps3": NO, "xbox360": NO, "wiiu": NO}

MODELS: dict[str, Model] = {
    "rg40xxv": Model("Anbernic RG40XXV", sticks=1, speed=H700),
    "rg40xxh": Model("Anbernic RG40XXH", sticks=2, speed=H700),
    "rgcubexx": Model("Anbernic RG CubeXX", sticks=2, speed=H700),
    "rg35xxh": Model("Anbernic RG35XX H", sticks=2, speed=H700),
    "rg35xxplus": Model("Anbernic RG35XX Plus", sticks=0, speed=H700),
    "rg35xxsp": Model("Anbernic RG35XX SP", sticks=0, speed=H700),
}
CUSTOM = "custom"  # a device described by hand: what it has, no speed limits known
HAS_FIELDS = ("sticks", "screens", "touch", "keyboard", "mouse", "analog_triggers", "mic", "motion")


def profile(raw) -> Model | None:
    """A device's profile column as a Model: a known model, or one described by hand. None when
    nothing was said, so no verdicts are given for it."""
    try:
        p = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        return None
    if not isinstance(p, dict):
        return None
    m = MODELS.get(p.get("model") or "")
    if m:
        return m
    if p.get("model") != CUSTOM:
        return None
    def num(k, lo, hi, d):
        try:
            return min(max(int(p.get(k, d)), lo), hi)
        except (TypeError, ValueError):
            return d
    return Model("", sticks=num("sticks", 0, 2, 0), screens=num("screens", 1, 2, 1),
                 **{k: bool(p.get(k)) for k in HAS_FIELDS if k not in ("sticks", "screens")})


def clean_profile(body) -> dict:
    """What the device form sends, as it is kept: a model id, or a custom description."""
    if not isinstance(body, dict):
        return {}
    model = str(body.get("model") or "")
    if model in MODELS:
        return {"model": model}
    if model != CUSTOM:
        return {}
    out: dict = {"model": CUSTOM}
    for k in HAS_FIELDS:
        if k in ("sticks", "screens"):
            try:
                out[k] = min(max(int(body.get(k) or (1 if k == "screens" else 0)), 0 if k == "sticks" else 1), 2)
            except (TypeError, ValueError):
                out[k] = 1 if k == "screens" else 0
        else:
            out[k] = bool(body.get(k))
    return out


def has(m: Model, need: str) -> bool:
    if need == "two_screens":
        return m.screens >= 2
    if need == "stick":
        return m.sticks >= 1
    if need in ("two_sticks", "c_buttons"):
        return m.sticks >= 2
    if need in ("touch", "keyboard", "mouse", "analog_triggers", "mic", "motion"):
        return bool(getattr(m, need))
    return need == "vertical"  # a light gun, a keypad, a paddle: no handheld has one


def fit(needs: dict[str, str], system_id: str, m: Model | None) -> dict | None:
    """How a game with `needs` ({need: level}) plays on a device of model `m`: {verdict, reasons},
    worst first. None for a device with no profile."""
    if m is None:
        return None
    reasons: list[tuple[str, str]] = []
    speed = m.speed.get(system_id)
    if speed == NO:
        reasons.append((NO, f"too slow for {systems.display(system_id)} games"))
    elif speed == AWKWARD:
        reasons.append((AWKWARD, f"runs only some {systems.display(system_id)} games well"))
    for nid, level in needs.items():
        n = NEEDS.get(nid)
        if not n or level != REQUIRED or n.without == FINE or has(m, nid):
            continue
        label = n.label if n.label[1:2] in (" ",) or n.label[1:2].isupper() else n.label[0].lower() + n.label[1:]
        reasons.append((n.without, f"needs {label}"))
    if not reasons:
        return {"verdict": FINE, "reasons": []}
    reasons.sort(key=lambda r: -_WORSE[r[0]])
    return {"verdict": reasons[0][0], "reasons": [r[1] for r in reasons]}


def describe(m: Model | None) -> str:
    """What a profile has, in a line for the device card."""
    if m is None:
        return ""
    parts = [{0: "no sticks", 1: "one stick", 2: "two sticks"}[m.sticks]]
    if m.screens >= 2:
        parts.append("two screens")
    parts += [w for k, w in (("touch", "touchscreen"), ("keyboard", "keyboard"), ("mouse", "mouse"),
                              ("analog_triggers", "analog triggers"), ("mic", "microphone"),
                              ("motion", "motion sensing")) if getattr(m, k)]
    return ", ".join(parts)


# -- what each game needs --------------------------------------------------------------------

MAME_SYSTEMS = ("arcade", "neogeo")


def machine(path: str) -> str:
    """The MAME machine a library file is: its name without folders or extension."""
    return dumps.machine(path)


class Found:
    """Everything MAME and Wikipedia said, held in memory for a run over many games; or, given one
    game and its article's title, only what was said of it (a game's page)."""

    def __init__(self, store, g: dict | None = None, title: str | None = None):
        self.by: dict[tuple[str, str], dict[str, str]] = {}
        if g is None:
            found = store.all("SELECT source, subject, need, level FROM needs_found")
            overrides = store.all("SELECT key, need, level FROM need_overrides")
        else:
            found = store.all("SELECT source, subject, need, level FROM needs_found WHERE (source = 'mame' AND "
                              "subject = ?) OR (source = 'wikipedia' AND subject = ?)", (machine(g["path"]), title or ""))
            overrides = store.all("SELECT key, need, level FROM need_overrides WHERE key = ?", (g["key"],))
        for r in found:
            self.by.setdefault((r["source"], r["subject"]), {})[r["need"]] = r["level"]
        self.overrides: dict[str, dict[str, str]] = {}
        for r in overrides:
            self.overrides.setdefault(r["key"], {})[r["need"]] = r["level"]

    def for_game(self, g: dict, title: str | None) -> dict[str, dict]:
        """{need: {level, source}} for a games row whose article is `title`."""
        out: dict[str, dict] = {}

        def add(needs: dict[str, str], source: str) -> None:
            for n, level in needs.items():
                if n in NEEDS and level in (REQUIRED, OPTIONAL):
                    out[n] = {"level": level, "source": source}
        add(system_needs(g["system"]), "system")
        if g["system"] in MAME_SYSTEMS:
            add(self.by.get(("mame", machine(g["path"])), {}), "mame")
        if title:
            add(self.by.get(("wikipedia", title), {}), "wikipedia")
        for n, level in self.overrides.get(g["key"], {}).items():
            if level == NONE:
                out.pop(n, None)
            elif n in NEEDS and level in (REQUIRED, OPTIONAL):
                out[n] = {"level": level, "source": "you"}
        return out


def titles(store, keys: list[str] | None = None) -> dict[str, str]:
    """Each library game's English Wikipedia title, from its Wikidata item or its system's catalogue;
    only `keys`' when given."""
    sql = """SELECT g.key, COALESCE(i.enwiki, c.enwiki) AS title FROM games g
             JOIN matches m ON m.key = g.key AND m.qid IS NOT NULL
             LEFT JOIN items i ON i.qid = m.qid
             LEFT JOIN catalog c ON c.system = g.system AND c.qid = m.qid"""
    out: dict[str, str] = {}
    if keys is None:
        rows = store.all(sql)
    else:
        rows = []
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            rows += store.all(f"{sql} WHERE g.key IN ({','.join('?' * len(part))})", part)
    for r in rows:
        if r["title"]:
            out[r["key"]] = r["title"]
    return out


def of_game(store, g: dict) -> dict[str, dict]:
    """One game's needs, {need: {level, source}}: reads only what was said of it."""
    title = titles(store, [g["key"]]).get(g["key"])
    return Found(store, g, title).for_game(g, title)


def set_override(store, key: str, need: str, level: str | None) -> None:
    """Set a game's need by hand (required, optional or none); None hands it back to the sources."""
    if need not in NEEDS:
        raise ValueError(f"no such need: {need}")
    if level is None:
        store.run("DELETE FROM need_overrides WHERE key=? AND need=?", (key, need))
        return
    if level not in (REQUIRED, OPTIONAL, NONE):
        raise ValueError("level must be required, optional or none")
    store.run("INSERT OR REPLACE INTO need_overrides(key, need, level, at) VALUES(?,?,?,?)",
              (key, need, level, time.time()))


def cleared(store, key: str) -> list[str]:
    """The needs you said a game doesn't have, though a source said it did."""
    return [r["need"] for r in store.all("SELECT need FROM need_overrides WHERE key=? AND level=?", (key, NONE))]


def shown(needs: dict[str, dict]) -> list[dict]:
    """A game's needs for its page, in NEEDS order."""
    return [{"id": n, "label": NEEDS[n].label, "group": NEEDS[n].group, **needs[n]}
            for n in NEEDS if n in needs]


def levels(needs: dict[str, dict]) -> dict[str, str]:
    return {n: v["level"] for n, v in needs.items()}


# -- MAME -------------------------------------------------------------------------------------

MAME_RELEASE = "https://api.github.com/repos/mamedev/mame/releases/latest"
MAME_MAX = 64 * 1024 * 1024  # the list is about 20 MB zipped
# MAME's control types, as needs. Joysticks, buttons and the rest need nothing a handheld lacks.
MAME_CONTROLS = {
    "lightgun": "lightgun", "trackball": "trackball", "dial": "paddle", "paddle": "paddle",
    "positional": "paddle", "pedal": "analog_triggers", "doublejoy": "two_sticks", "mouse": "mouse",
    "keyboard": "keyboard", "keypad": "keypad", "mahjong": "keyboard", "hanafuda": "keyboard",
    "stick": "stick",
}


def mame_release(fetch=None) -> tuple[str, str]:
    """The newest MAME release's name and where its zipped machine list is: one small request."""
    fetch = fetch or _fetch
    rel = json.loads(fetch(MAME_RELEASE))
    for a in rel.get("assets") or []:
        if str(a.get("name", "")).endswith("lx.zip"):
            return str(rel.get("tag_name") or a["name"]), a["browser_download_url"]
    raise ValueError("the MAME release has no machine list")


def mame_list(fetch=None) -> tuple[str, bytes]:
    """The newest MAME release's name and its zipped machine list."""
    tag, url = mame_release(fetch)
    return tag, (fetch or _fetch)(url)


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": boxart.AGENT})
    with urllib.request.urlopen(req, timeout=300) as r:
        data = r.read(MAME_MAX + 1)
    if len(data) > MAME_MAX:
        raise ValueError("the MAME machine list is too large")
    return data


def mame_read(xml_stream) -> tuple[dict[str, dict[str, str]], list[dict]]:
    """MAME's -listxml in one pass: ({machine: {need: required}} for machines that need anything,
    every machine as mame.machine keeps it)."""
    out: dict[str, dict[str, str]] = {}
    machines: list[dict] = []
    for _ev, el in ET.iterparse(xml_stream, events=("end",)):
        if el.tag != "machine":
            continue
        name = el.get("name") or ""
        if name and el.get("isdevice") != "yes" and el.get("isbios") != "yes" and el.get("runnable") != "no":
            got: dict[str, str] = {}
            disp = el.find("display")
            if disp is not None and disp.get("rotate") in ("90", "270"):
                got["vertical"] = REQUIRED
            inp = el.find("input")
            if inp is not None:
                for c in inp.findall("control"):
                    n = MAME_CONTROLS.get(c.get("type") or "")
                    if n:
                        got[n] = REQUIRED
            if got:
                out[name.lower()] = got
        m = mame.machine(el)
        if m is not None:
            machines.append(m)
        el.clear()
    return out, machines


def mame_needs(xml_stream) -> dict[str, dict[str, str]]:
    """{machine: {need: required}} from MAME's -listxml, for machines that need anything."""
    return mame_read(xml_stream)[0]


# Raised when what a reading of MAME's list keeps changes, so the list is downloaded again once
# though MAME published nothing new. 2: the Arcade's and the Neo Geo's games (mame.py).
MAME_READING = 2


def read_mame(store, fetch=None) -> dict:
    """Read MAME's newest machine list, when MAME published a release since the last reading (or
    the reading kept more since): what it says machines need, and the Arcade's and the Neo Geo's
    games (mame.keep). Otherwise one request to GitHub's API asks, and the last reading stands."""
    tag, url = mame_release(fetch)
    last = store.setting(MAME_STATE)
    if isinstance(last, dict) and last.get("release") == tag and last.get("reading") == MAME_READING:
        return {k: last[k] for k in ("release", "machines", "games", "reading") if k in last}
    data = (fetch or _fetch)(url)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if n.endswith(".xml")]
        if not names:
            raise ValueError("the MAME machine list has no XML in it")
        with zf.open(names[0]) as f:
            found, machines = mame_read(f)
    if not found:
        raise ValueError("the MAME machine list named no controls")
    _replace(store, "mame", found)
    games = mame.keep(store, machines, tag)
    return {"release": tag, "machines": len(found), "games": games, "reading": MAME_READING}


# -- Wikipedia --------------------------------------------------------------------------------

# (category, need, level, specific). A specific category says required or optional outright and is
# read first; a broad one only adds what no specific one said, and goes one level into subcategories.
CATEGORIES = (
    ("NES Zapper-required games", "lightgun", REQUIRED, True),
    ("Super Scope-required games", "lightgun", REQUIRED, True),
    ("Super NES Mouse-required games", "mouse", REQUIRED, True),
    ("NES Zapper-compatible games", "lightgun", OPTIONAL, True),
    ("Super Scope-compatible games", "lightgun", OPTIONAL, True),
    ("Super NES Mouse-compatible games", "mouse", OPTIONAL, True),
    # A game counts here for its every version, ports included (Lethal Enforcers on a Mega Drive
    # pad, Marble Madness on a NES), so these only say a game works with the device.
    ("Light gun games", "lightgun", OPTIONAL, False),
    ("Trackball video games", "trackball", OPTIONAL, False),
    ("Twin-stick shooters", "two_sticks", REQUIRED, False),
    ("Microphone-controlled video games", "mic", REQUIRED, False),
)


def members(client, category: str, kind: str = "page") -> list[str]:
    """The titles in a category: articles (kind page) or subcategories (subcat)."""
    out: list[str] = []
    params = {"action": "query", "format": "json", "formatversion": "2", "list": "categorymembers",
              "cmtitle": f"Category:{category}", "cmtype": kind, "cmlimit": "500", "maxlag": "5"}
    if kind == "page":
        params["cmnamespace"] = "0"
    while True:
        doc = client.json(wikipedia.API, params)
        out += [m["title"] for m in ((doc.get("query") or {}).get("categorymembers") or [])
                if isinstance(m, dict) and m.get("title")]
        cont = (doc.get("continue") or {}).get("cmcontinue")
        if not cont:
            return out
        params["cmcontinue"] = cont


def wikipedia_needs(client) -> dict[str, dict[str, str]]:
    """{title: {need: level}} from the CATEGORIES."""
    out: dict[str, dict[str, str]] = {}
    for cat, need, level, specific in sorted(CATEGORIES, key=lambda c: not c[3]):
        pages = members(client, cat)
        if not specific:
            for sub in members(client, cat, "subcat"):
                pages += members(client, sub.split(":", 1)[-1])
        for t in pages:
            mine = out.setdefault(t, {})
            if specific:
                mine.setdefault(need, level)  # required categories come first
            elif need not in mine:
                mine[need] = level
    return out


WIKI_STATE = "needs_wikipedia_read"
MAME_STATE = "needs_mame_read"
FAILURE = ("needs", "sources")
DAYS = 30
DAY = 86400


def read_wikipedia(store, client) -> dict:
    found = wikipedia_needs(client)
    if not found:
        raise WikiError("the input device categories were empty")
    _replace(store, "wikipedia", found)
    return {"articles": len(found)}


def _replace(store, source: str, found: dict[str, dict[str, str]]) -> None:
    with store._write_lock, store.connect() as db:
        db.execute("DELETE FROM needs_found WHERE source=?", (source,))
        db.executemany("INSERT INTO needs_found(source, subject, need, level) VALUES(?,?,?,?)",
                       [(source, s, n, lv) for s, ns in found.items() for n, lv in ns.items()])


def due(store, now: float | None = None) -> list[str]:
    """The sources due a reading: a month since the last, or MAME's read by an older MAME_READING;
    no failure still waited out."""
    now = time.time() if now is None else now
    if history.failed_recently(store, *FAILURE, now):
        return []
    out = []
    for source, key in (("mame", MAME_STATE), ("wikipedia", WIKI_STATE)):
        st = store.setting(key)
        at = st.get("at", 0) if isinstance(st, dict) else 0
        if not isinstance(at, (int, float)) or now - at >= DAYS * DAY \
                or (source == "mame" and isinstance(st, dict) and st.get("reading", 1) < MAME_READING):
            out.append(source)
    return out


def refresh(store, client, fetch=None, sources: list[str] | None = None, stop=None) -> dict:
    """Read the sources that are due (or `sources`). One that fails keeps what it read before; the
    reading is tried again a day, then a week, then a month later. A closed Wikimedia gate or a stop
    is raised, as everywhere."""
    report: dict = {}
    errors: list[str] = []
    for source in sources if sources is not None else due(store):
        if stop is not None and stop.is_set():
            break
        try:
            if source == "mame":
                report["mame"] = read_mame(store, fetch)
                store.set_setting(MAME_STATE, {"at": time.time(), **report["mame"]})
            else:
                report["wikipedia"] = read_wikipedia(store, client)
                store.set_setting(WIKI_STATE, {"at": time.time(), **report["wikipedia"]})
        except (Unavailable, Stopped):
            raise
        except Exception as e:
            errors.append(f"{source}: {e}")
    if errors:
        history.record_failure(store, *FAILURE, RuntimeError("; ".join(errors)))
        report["errors"] = errors
    elif report:
        history.clear_failure(store, *FAILURE)
    return report
