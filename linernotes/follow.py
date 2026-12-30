"""The systems you follow: every system with games on your shelf, and those picked to explore.

A library brings its own systems. Exploring adds more, picked during setup ("Just explore"), on
Settings or with Follow on a system's page; they live in the setting ``followed_systems``, with or
without a library. Everything that means "your systems" (Discover's bands, the Systems page, the
Timeline, the machines read in the background, the years' stories) asks ``followed``, so a server
with no library at all has systems too. With no picks, ``followed`` is the shelf's systems, exactly
as before exploring existed.

``has_library`` says whether the server has games of its own: the page says "your shelf" and
offers Request and Send only then (Request also when a plugin acts on requests), and the bands
tell the games read for the followed systems in its place (``games_sql``).

``exploring`` is the setup's choice, "From my library" or "Just explore" (the setting
``explore``): which path setup takes and how Discover introduces itself. Before anyone has
chosen, a server with no games is exploring.
"""

from __future__ import annotations

from . import adult, systems

SETTING = "followed_systems"

# The quick picks on setup's "What to explore", in the order shown: a group of systems added at once.
GROUPS = (
    ("16bit", "The 16-bit years", ("pcengine", "megadrive", "snes", "neogeo", "segacd", "sega32x")),
    ("nintendo", "Everything Nintendo", tuple(s.id for s in systems.SYSTEMS if s.maker == "Nintendo")),
    ("computers", "Home computers", tuple(s.id for s in systems.SYSTEMS if s.kind == "computer")),
    ("arcade", "The arcade", ("arcade", "neogeo")),
)


def readable(sid: str) -> bool:
    """Whether a system can be followed: one Wikidata lists games for."""
    s = systems.get(sid)
    return bool(s and s.platforms)


def picked(store) -> list[str]:
    """The systems picked to explore, in the order picked: known ones only."""
    chosen = store.setting(SETTING, [])
    if not isinstance(chosen, list):
        return []
    return list(dict.fromkeys(s for s in chosen if isinstance(s, str) and readable(s)))


def shelf(store) -> list[str]:
    """The systems with games on your shelf (not hidden), oldest first."""
    rows = [r["system"] for r in store.all("SELECT DISTINCT system FROM games WHERE hidden = 0")]
    return _oldest_first(s for s in rows if systems.get(s))


def followed(store) -> list[str]:
    """Every system you follow: the shelf's and the picked ones, oldest first."""
    return _oldest_first({*shelf(store), *picked(store)})


def _oldest_first(ids) -> list[str]:
    return sorted(set(ids), key=lambda s: (systems.get(s).year, s))


def has_library(store) -> bool:
    """Whether the server has games of its own (any game not hidden)."""
    return bool(store.one("SELECT 1 AS x FROM games WHERE hidden = 0 LIMIT 1"))


def exploring(store) -> bool:
    """The setup's choice: True for "Just explore". Until it is made, True when there are no games."""
    chosen = store.setting("explore")
    return chosen if isinstance(chosen, bool) else not has_library(store)


def check(ids) -> list[str]:
    """A list of systems to follow, as the settings take it: refused unless every one is known and
    Wikidata lists games for it."""
    if not isinstance(ids, list) or not all(isinstance(s, str) and readable(s) for s in ids):
        raise ValueError("followed_systems takes a list of system ids that Wikidata lists games for.")
    return list(dict.fromkeys(ids))


def set_picked(store, ids) -> list[str]:
    store.set_setting(SETTING, check(ids))
    return picked(store)


def follow(store, sid: str, on: bool = True) -> list[str]:
    """Follow one system more, or stop following it (a shelf's system stays followed regardless)."""
    if not readable(sid):
        raise ValueError(f"No system to follow: {sid}")
    now = [s for s in picked(store) if s != sid]
    return set_picked(store, now + [sid] if on else now)


def games_sql(store, every: bool = False) -> tuple[str, list]:
    """The games the page tells about as yours, as SQL giving ``(system, qid, year)`` rows (a row
    per copy: one qid may come more than once), and its arguments: the library's matched games when there is a library, else the catalogue games of the
    followed systems whose credits have been read (the reading goes best known first, so these are
    the best-known games), less those no dump backs on that system (``catalog.dumped`` 0: filed
    under a system they never came out on). Without adult games while those are hidden, unless `every`:
    what is read and ranked doesn't follow what is shown."""
    if has_library(store):
        return ("SELECT g.system AS system, m.qid AS qid, g.year AS year FROM matches m JOIN games g "
                "ON g.key = m.key WHERE g.hidden = 0 AND m.qid IS NOT NULL"
                + ("" if every else adult.game_sql(store, "g")), [])
    ids = picked(store)
    if not ids:
        return "SELECT NULL AS system, NULL AS qid, NULL AS year WHERE 0", []
    return (f"""SELECT c.system AS system, c.qid AS qid, c.year AS year FROM catalog c JOIN items i ON i.qid = c.qid
                WHERE c.system IN ({','.join('?' * len(ids))}) AND COALESCE(c.kind, '') = ''
                AND c.dumped IS NOT 0 AND i.label IS NOT NULL{"" if every else adult.catalog_sql(store, "c")}""", ids)


def view(store) -> dict:
    """What the page needs to know to say "your shelf" or "the systems you follow"."""
    ids = followed(store)
    return {"library": has_library(store), "exploring": exploring(store), "picked": picked(store),
            "followed": [{"id": s, "name": systems.display(s), "short": systems.short(s)} for s in ids]}
