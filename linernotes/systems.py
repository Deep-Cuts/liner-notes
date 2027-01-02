"""The systems Liner Notes knows: names, Wikidata platforms, folder names.

A library folder may use RetroPie, Batocera/Knulli or EmulationStation-DE
names for the same system (``coleco`` / ``colecovision``, ``gc`` /
``gamecube``). ``ALIASES`` maps every folder name seen in the wild to one
canonical id; ``knulli`` is the folder a Knulli device keeps that system in.

``platforms`` are Wikidata items (the "platform" property, P400, of a game
points at them). A system may list more than one: Game Boy Color games are
often filed under the Game Boy, Famicom Disk System games under the NES.
The ids were checked against Wikidata by counting the games that point at
each one.

Liner Notes is about game history, so a system joins only once its maker has
stopped making it: nothing from the generation still on sale (Nate,
2026-12-15). ``NOT_YET`` names the machines that wait, and a test keeps them
out.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class System:
    id: str
    name: str
    maker: str
    year: int
    platforms: tuple[str, ...] = ()
    knulli: str = ""
    header: str = ""  # cartridge.py parser name
    dat: str = ""  # No-Intro DAT name prefix
    aliases: tuple[str, ...] = field(default_factory=tuple)
    kind: str = "console"  # console, handheld, computer, arcade


SYSTEMS: tuple[System, ...] = (
    System("nes", "Nintendo Entertainment System", "Nintendo", 1983, ("Q172742",), "nes", "nes",
           "Nintendo - Nintendo Entertainment System", ("famicom", "nesh")),
    System("fds", "Famicom Disk System", "Nintendo", 1986, ("Q135321", "Q172742"), "fds", "",
           "Nintendo - Family Computer Disk System"),
    System("snes", "Super Nintendo Entertainment System", "Nintendo", 1990, ("Q183259",), "snes", "snes",
           "Nintendo - Super Nintendo Entertainment System", ("sfc", "superfamicom", "snesh", "satellaview", "sufami")),
    System("n64", "Nintendo 64", "Nintendo", 1996, ("Q184839",), "n64", "n64", "Nintendo - Nintendo 64",
           ("n64dd",)),
    System("gb", "Game Boy", "Nintendo", 1989, ("Q186437",), "gb", "gb", "Nintendo - Game Boy",
           ("gameboy", "gbh"), "handheld"),
    System("gbc", "Game Boy Color", "Nintendo", 1998, ("Q203992", "Q186437"), "gbc", "gb",
           "Nintendo - Game Boy Color", ("gameboycolor", "gbch"), "handheld"),
    System("gba", "Game Boy Advance", "Nintendo", 2001, ("Q188642",), "gba", "gba",
           "Nintendo - Game Boy Advance", ("gameboyadvance", "gbah"), "handheld"),
    System("virtualboy", "Virtual Boy", "Nintendo", 1995, ("Q164651",), "virtualboy", "",
           "Nintendo - Virtual Boy", ("vb",)),
    System("gamecube", "GameCube", "Nintendo", 2001, ("Q182172",), "gamecube", "", "",
           ("gc", "ngc")),
    System("nds", "Nintendo DS", "Nintendo", 2004, ("Q170323",), "nds", "", "Nintendo - Nintendo DS",
           ("ds", "dsi"), "handheld"),
    System("3ds", "Nintendo 3DS", "Nintendo", 2011, ("Q203597",), "3ds", "", "", ("n3ds",), "handheld"),
    System("wii", "Wii", "Nintendo", 2006, ("Q8079",), "wii", "", ""),
    System("wiiu", "Wii U", "Nintendo", 2012, ("Q56942",), "wiiu", "", ""),
    System("gameandwatch", "Game & Watch", "Nintendo", 1980, ("Q215034",), "gameandwatch", "", "",
           ("gw", "lcdgames"), "handheld"),
    System("megadrive", "Mega Drive / Genesis", "Sega", 1988, ("Q10676",), "megadrive", "megadrive",
           "Sega - Mega Drive - Genesis", ("genesis", "md", "megadriveh", "genh")),
    System("mastersystem", "Master System", "Sega", 1985, ("Q209868",), "mastersystem", "sms",
           "Sega - Master System - Mark III", ("sms", "mark3")),
    System("gamegear", "Game Gear", "Sega", 1990, ("Q751719",), "gamegear", "sms", "Sega - Game Gear",
           ("gg", "gamegearh"), "handheld"),
    System("sg1000", "SG-1000", "Sega", 1983, ("Q1136956",), "sg1000", "", "Sega - SG-1000",
           ("sg-1000",)),
    System("sega32x", "32X", "Sega", 1994, ("Q1063978",), "sega32x", "megadrive", "Sega - 32X",
           ("32x",)),
    System("segacd", "Sega CD / Mega-CD", "Sega", 1991, ("Q1047516",), "segacd", "", "",
           ("megacd",)),
    System("saturn", "Saturn", "Sega", 1994, ("Q200912",), "saturn", "", ""),
    System("dreamcast", "Dreamcast", "Sega", 1998, ("Q184198",), "dreamcast", "", "", ("dc",)),
    System("psx", "PlayStation", "Sony", 1994, ("Q10677",), "psx", "", "", ("ps1", "playstation")),
    System("ps2", "PlayStation 2", "Sony", 2000, ("Q10680",), "ps2", "", ""),
    System("psp", "PlayStation Portable", "Sony", 2004, ("Q170325",), "psp", "", "", (), "handheld"),
    System("ps3", "PlayStation 3", "Sony", 2006, ("Q10683",), "ps3", "", ""),
    System("vita", "PlayStation Vita", "Sony", 2011, ("Q188808",), "psvita", "", "", ("psvita", "psv"),
           "handheld"),
    System("xbox", "Xbox", "Microsoft", 2001, ("Q132020",), "xbox", "", ""),
    System("xbox360", "Xbox 360", "Microsoft", 2005, ("Q48263",), "xbox360", "", "", ("x360",)),
    System("pcengine", "PC Engine / TurboGrafx-16", "NEC", 1987, ("Q1057377",), "pcengine", "",
           "NEC - PC Engine - TurboGrafx-16", ("tg16", "turbografx16", "pce", "pcenginecd", "supergrafx")),
    System("atari2600", "Atari 2600", "Atari", 1977, ("Q206261",), "atari2600", "", "Atari - 2600",
           ("a2600",)),
    System("atari5200", "Atari 5200", "Atari", 1982, ("Q743222",), "atari5200", "", "Atari - 5200"),
    System("atari7800", "Atari 7800", "Atari", 1986, ("Q753600",), "atari7800", "a78",
           "Atari - 7800"),
    System("lynx", "Atari Lynx", "Atari", 1989, ("Q753657",), "lynx", "lynx", "Atari - Lynx",
           ("atarilynx",), "handheld"),
    System("jaguar", "Atari Jaguar", "Atari", 1993, ("Q650601",), "jaguar", "", "Atari - Jaguar",
           ("atarijaguar",)),
    System("atari800", "Atari 8-bit computers", "Atari", 1979, ("Q249075",), "atari800", "", "",
           (), "computer"),
    System("atarist", "Atari ST", "Atari", 1985, ("Q627302",), "atarist", "", "", (), "computer"),
    System("colecovision", "ColecoVision", "Coleco", 1982, ("Q1046862",), "colecovision", "",
           "Coleco - ColecoVision", ("coleco",)),
    System("intellivision", "Intellivision", "Mattel", 1979, ("Q1061441",), "intellivision", "",
           "Mattel - Intellivision"),
    System("vectrex", "Vectrex", "GCE", 1982, ("Q767631",), "vectrex", "", "GCE - Vectrex"),
    System("odyssey2", "Odyssey² / Videopac", "Magnavox / Philips", 1978, ("Q576932",), "o2em", "",
           "Magnavox - Odyssey2", ("videopac", "o2em")),
    System("ngp", "Neo Geo Pocket", "SNK", 1998, ("Q939881",), "ngp", "", "SNK - Neo Geo Pocket",
           (), "handheld"),
    System("ngpc", "Neo Geo Pocket Color", "SNK", 1999, ("Q1977455", "Q939881"), "ngpc", "",
           "SNK - Neo Geo Pocket Color", (), "handheld"),
    System("wonderswan", "WonderSwan", "Bandai", 1999, ("Q1065792",), "wswan", "",
           "Bandai - WonderSwan", ("wswan", "ws"), "handheld"),
    System("wonderswancolor", "WonderSwan Color", "Bandai", 2000, ("Q1048035", "Q1065792"), "wswanc",
           "", "Bandai - WonderSwan Color", ("wswanc", "wsc"), "handheld"),
    System("neogeo", "Neo Geo", "SNK", 1990, ("Q1054350", "Q3338058"), "neogeo", "", "", (),
           "arcade"),
    System("arcade", "Arcade", "Various", 1971, ("Q192851",), "mame", "", "",
           ("mame", "fba", "fbneo", "mame-libretro", "mame-advmame", "mame-mame4all", "cps1",
            "cps2", "cps3", "naomi", "naomi2", "atomiswave", "systemsp", "model2", "model3",
            "triforce", "aleck64"), "arcade"),
    System("channelf", "Fairchild Channel F", "Fairchild", 1976, ("Q1053294",), "channelf", "",
           "Fairchild - Channel F"),
    System("pico", "Sega Pico", "Sega", 1993, ("Q1374482",), "pico", "", "Sega - PICO"),
    System("pokemini", "Pok\u00e9mon Mini", "Nintendo", 2001, ("Q1759168",), "pokemini", "",
           "Nintendo - Pokemon Mini", (), "handheld"),
    System("supervision", "Watara Supervision", "Watara", 1992, ("Q732683",), "supervision", "",
           "Watara - Supervision", (), "handheld"),
    System("megaduck", "Mega Duck", "Welback Holdings", 1993, ("Q733136",), "megaduck", "", "",
           (), "handheld"),
    System("gx4000", "Amstrad GX4000", "Amstrad", 1990, ("Q981935",), "gx4000", "", ""),
    System("neogeocd", "Neo Geo CD", "SNK", 1994, ("Q2703883",), "neogeocd", "", ""),
    System("pcfx", "PC-FX", "NEC", 1994, ("Q1136902",), "pcfx", "", ""),
    System("zxspectrum", "ZX Spectrum", "Sinclair", 1982, ("Q23882",), "zxspectrum", "", "",
           ("zx", "spectrum"), "computer"),
    System("c64", "Commodore 64", "Commodore", 1982, ("Q99775",), "c64", "", "", (), "computer"),
    System("amiga", "Amiga", "Commodore", 1985, ("Q100047",), "amiga500", "", "",
           ("amiga500", "amiga1200", "amigacd32", "amigacdtv"), "computer"),
    System("amstradcpc", "Amstrad CPC", "Amstrad", 1984, ("Q478829",), "amstradcpc", "", "",
           ("cpc",), "computer"),
    System("msx", "MSX", "Microsoft / ASCII", 1983, ("Q853547",), "msx1", "", "",
           ("msx1", "msx2", "msx2+", "msxturbor"), "computer"),
    System("apple2", "Apple II", "Apple", 1977, ("Q3017175",), "apple2", "", "", (), "computer"),
    System("samcoupe", "SAM Coupé", "Miles Gordon Technology", 1989, ("Q1188778",), "samcoupe", "",
           "", (), "computer"),
    System("coco", "TRS-80 Color Computer", "Tandy", 1980, ("Q1411846",), "coco", "", "", (),
           "computer"),
    System("dragon", "Dragon 32/64", "Dragon Data", 1982, ("Q1238768",), "dragon", "", "",
           ("dragon32",), "computer"),
    System("dos", "MS-DOS", "Microsoft", 1981, ("Q170434",), "dos", "", "", ("pc", "msdos"),
           "computer"),
    System("macintosh", "Macintosh", "Apple", 1984, ("Q75687",), "macintosh", "", "", ("mac",),
           "computer"),
    System("pdp1", "PDP-1", "Digital Equipment Corporation", 1959, ("Q1758866",), "", "", "", (),
           "computer"),
)

BY_ID: dict[str, System] = {s.id: s for s in SYSTEMS}

# Machines still made or sold on 2026-12-15, kept out until they retire (see the module's note).
NOT_YET = frozenset({"switch", "switch2", "ps4", "ps5", "xboxseries", "xboxseriesx"})

# The kinds of system whose verified dump lists (No-Intro's, Redump's) are whole enough to say which
# games came out on it, so that a game none of its dumps backs is taken for one that didn't
# (dumps.py, docs/design/dump-backed-catalogue.md). The Arcade's and the Neo Geo's list is MAME's list
# of machines (mame.py); computers' lists are partial (TOSEC's by its own say), so a dump missing there
# says little.
TRUSTED_KINDS = ("console", "handheld", "arcade")
ALIASES: dict[str, str] = {}
for _s in SYSTEMS:
    ALIASES[_s.id] = _s.id
    for _a in _s.aliases:
        ALIASES.setdefault(_a, _s.id)

# Folders that hold emulator support files rather than games.
NOT_GAMES = {"bios", "ports", "scummvm", "zmachine", "daphne", "ags", "pico8", "steam", "flatpak",
             "moonlight", "kodi", "media", "images", "videos", "manuals", "downloaded_images"}


def canonical(folder: str) -> str | None:
    """The canonical system id for a library folder name, or None for a
    folder of support files. An unknown folder keeps its own name."""
    key = folder.strip().lower()
    if not key or key in NOT_GAMES or key.startswith("."):
        return None
    return ALIASES.get(key, key)


def get(system_id: str) -> System | None:
    return BY_ID.get(system_id)


def trusted(system_id: str) -> bool:
    """Whether the system's dump lists decide which games came out on it (TRUSTED_KINDS)."""
    s = BY_ID.get(system_id)
    return bool(s and s.kind in TRUSTED_KINDS)


def display(system_id: str) -> str:
    s = BY_ID.get(system_id)
    return s.name if s else system_id


# The few letters a cover's corner has room for, as players say them.
SHORT = {
    "nes": "NES", "fds": "FDS", "snes": "SNES", "n64": "N64", "gb": "GB", "gbc": "GBC", "gba": "GBA",
    "virtualboy": "VB", "gamecube": "GC", "gameandwatch": "G&W", "megadrive": "MD", "mastersystem": "SMS",
    "gamegear": "GG", "sg1000": "SG-1000", "sega32x": "32X", "segacd": "SCD", "saturn": "SATURN",
    "dreamcast": "DC", "psx": "PS1", "ps2": "PS2", "psp": "PSP", "ps3": "PS3", "vita": "VITA",
    "nds": "DS", "3ds": "3DS", "wii": "WII", "wiiu": "WII U", "xbox": "XBOX", "xbox360": "360",
    "pcengine": "PCE", "atari2600": "2600",
    "atari5200": "5200", "atari7800": "7800", "lynx": "LYNX", "jaguar": "JAGUAR", "atari800": "ATARI 8-BIT",
    "atarist": "ST", "colecovision": "COLECO", "intellivision": "INTV", "vectrex": "VECTREX",
    "odyssey2": "O²", "ngp": "NGP", "ngpc": "NGPC", "wonderswan": "WS", "wonderswancolor": "WSC",
    "neogeo": "NEO GEO", "arcade": "ARCADE", "zxspectrum": "ZX", "c64": "C64", "amiga": "AMIGA",
    "amstradcpc": "CPC", "msx": "MSX", "apple2": "APPLE II", "samcoupe": "SAM", "coco": "COCO",
    "channelf": "CH F", "pico": "PICO", "pokemini": "POKEMINI", "supervision": "SV", "megaduck": "DUCK",
    "gx4000": "GX4000", "neogeocd": "NG CD", "pcfx": "PC-FX",
    "dragon": "DRAGON", "dos": "DOS", "macintosh": "MAC", "pdp1": "PDP-1",
}


def short(system_id: str) -> str:
    return SHORT.get(system_id) or system_id.upper()[:10]


# Folder names Knulli (and Batocera, which it follows) uses for its own
# systems. A library folder with one of these names keeps it on the device:
# "fbneo" and "mame" are both arcade here, but different emulators there.
KNULLI_FOLDERS = frozenset("""
    3do amiga1200 amiga500 amigacd32 amigacdtv amstradcpc apple2 atari2600 atari5200
    atari7800 atari800 atarist atomiswave aleck64 c128 c20 c64 coco colecovision cps1 cps2 cps3
    daphne dos dragon32 dreamcast fbneo fds gamecube gamegear gb gb2players gba gbc
    gbc2players gw intellivision jaguar lynx mame mastersystem megadrive model2 model3 msx1 msx2
    msx2+ msxturbor n64 n64dd naomi naomi2 nds neogeo neogeocd nes ngp ngpc o2em pcengine
    pcenginecd pcfx pdp1 ps2 psp psx samcoupe satellaview saturn sega32x segacd sg1000
    snes sufami supergrafx systemsp triforce vectrex virtualboy wswan wswanc zxspectrum
    channelf
    pico
    pokemini
    supervision
    megaduck
    gx4000
""".split())
