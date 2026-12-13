"""Usenet release names, read for people: which system a release is for, its region, what kind of
download it is, and what each acronym in the name means.

Release names pack a lot into a few letters. ``Golden.Axe.III.USA.SMD.VC.WII-P2P`` is the Mega Drive
game (SMD, Sega Mega Drive) in a Wii Virtual Console package (VC, WII), released by the group P2P.
``describe`` keeps the two apart: the system a game was made for (its *origin*) and the system the
download runs on (its *host*), which differ for re-releases: Virtual Console, Xbox Live Arcade,
PlayStation Network, Steam and phone ports. ``verdict`` then says what that means for the system a
game was requested on.

The names follow no standard, so this reads what is there and says so when it finds nothing.
"""

from __future__ import annotations

import re

from . import systems

# Release words that name a system: token (lower case) -> (system id, the acronym's meaning).
# A system id from systems.py is a system the library can hold; the others are hosts below.
PLATFORM_WORDS: dict[str, tuple[str, str]] = {
    # Nintendo
    "nes": ("nes", "Nintendo Entertainment System"), "famicom": ("nes", "Famicom"),
    "fds": ("fds", "Famicom Disk System"),
    "snes": ("snes", "Super Nintendo"), "sfc": ("snes", "Super Famicom"),
    "superfamicom": ("snes", "Super Famicom"),
    "n64": ("n64", "Nintendo 64"),
    "gameboy": ("gb", "Game Boy"), "gbc": ("gbc", "Game Boy Color"), "gba": ("gba", "Game Boy Advance"),
    "vb": ("virtualboy", "Virtual Boy"), "virtualboy": ("virtualboy", "Virtual Boy"),
    "ngc": ("gamecube", "Nintendo GameCube"), "gamecube": ("gamecube", "GameCube"),
    "nds": ("nds", "Nintendo DS"), "3ds": ("3ds", "Nintendo 3DS"),
    "wii": ("wii", "Nintendo Wii"), "wiiu": ("wiiu", "Nintendo Wii U"),
    "nsw": ("switch", "Nintendo Switch"), "switch": ("switch", "Nintendo Switch"),
    # Sega
    "smd": ("megadrive", "Sega Mega Drive (also the Super Magic Drive copier's ROM format)"),
    "md": ("megadrive", "Mega Drive"), "megadrive": ("megadrive", "Mega Drive"),
    "genesis": ("megadrive", "Sega Genesis"), "gen": ("megadrive", "Sega Genesis"),
    "sms": ("mastersystem", "Sega Master System"), "mastersystem": ("mastersystem", "Master System"),
    "gamegear": ("gamegear", "Game Gear"),
    "32x": ("sega32x", "Sega 32X"), "segacd": ("segacd", "Sega CD"), "megacd": ("segacd", "Mega-CD"),
    "saturn": ("saturn", "Sega Saturn"), "dreamcast": ("dreamcast", "Sega Dreamcast"),
    "sg1000": ("sg1000", "Sega SG-1000"),
    # Sony
    "psx": ("psx", "PlayStation"), "ps1": ("psx", "PlayStation"), "ps2": ("ps2", "PlayStation 2"),
    "ps3": ("ps3", "PlayStation 3"), "ps4": ("ps4", "PlayStation 4"), "ps5": ("ps5", "PlayStation 5"),
    "psp": ("psp", "PlayStation Portable"), "psv": ("vita", "PlayStation Vita"),
    "vita": ("vita", "PlayStation Vita"), "psvita": ("vita", "PlayStation Vita"),
    # Microsoft
    "xbox": ("xbox", "Xbox"), "xbox360": ("xbox360", "Xbox 360"), "x360": ("xbox360", "Xbox 360"),
    "xboxone": ("xboxone", "Xbox One"), "xb1": ("xboxone", "Xbox One"),
    # Others the library can hold
    "pce": ("pcengine", "PC Engine"), "tg16": ("pcengine", "TurboGrafx-16"),
    "turbografx": ("pcengine", "TurboGrafx-16"), "neogeo": ("neogeo", "Neo Geo"),
    "mame": ("arcade", "MAME, the arcade emulator"), "arcade": ("arcade", "arcade"),
    "atari2600": ("atari2600", "Atari 2600"), "a2600": ("atari2600", "Atari 2600"),
    "lynx": ("lynx", "Atari Lynx"), "jaguar": ("jaguar", "Atari Jaguar"),
    "amiga": ("amiga", "Amiga"), "c64": ("c64", "Commodore 64"), "zx": ("zxspectrum", "ZX Spectrum"),
    "spectrum": ("zxspectrum", "ZX Spectrum"), "cpc": ("amstradcpc", "Amstrad CPC"), "msx": ("msx", "MSX"),
    "dos": ("dos", "MS-DOS"), "msdos": ("dos", "MS-DOS"), "dosbox": ("dos", "DOSBox, the DOS emulator"),
    "wonderswan": ("wonderswan", "WonderSwan"), "ngp": ("ngp", "Neo Geo Pocket"),
    "ngpc": ("ngpc", "Neo Geo Pocket Color"), "colecovision": ("colecovision", "ColecoVision"),
    "intellivision": ("intellivision", "Intellivision"),
    # Computers and phones of today
    "pc": ("windows", "PC (Windows)"), "win": ("windows", "Windows"), "win32": ("windows", "Windows"),
    "win64": ("windows", "Windows"), "windows": ("windows", "Windows"),
    "mac": ("mac", "Mac"), "macos": ("mac", "macOS"), "osx": ("mac", "macOS"), "linux": ("linux", "Linux"),
    "android": ("android", "Android"), "apk": ("android", "Android app package"),
    "ios": ("ios", "iOS"), "iphone": ("ios", "iPhone"), "ipad": ("ios", "iPad"), "ipa": ("ios", "iOS app package"),
    "blackberry": ("blackberry", "BlackBerry"),
}
# Names of two or more words ("Game Boy Advance"), read before single words, longest first.
PLATFORM_PHRASES: dict[tuple[str, ...], tuple[str, str]] = {
    ("game", "boy"): ("gb", "Game Boy"), ("mega", "drive"): ("megadrive", "Mega Drive"),
    ("game", "boy", "advance"): ("gba", "Game Boy Advance"), ("game", "boy", "advanced"): ("gba", "Game Boy Advance"),
    ("gameboy", "advance"): ("gba", "Game Boy Advance"), ("gameboy", "advanced"): ("gba", "Game Boy Advance"),
    ("game", "boy", "color"): ("gbc", "Game Boy Color"), ("game", "boy", "colour"): ("gbc", "Game Boy Color"),
    ("gameboy", "color"): ("gbc", "Game Boy Color"), ("gameboy", "colour"): ("gbc", "Game Boy Color"),
    ("super", "nintendo"): ("snes", "Super Nintendo"), ("super", "famicom"): ("snes", "Super Famicom"),
    ("nintendo", "64"): ("n64", "Nintendo 64"), ("nintendo", "ds"): ("nds", "Nintendo DS"),
    ("nintendo", "3ds"): ("3ds", "Nintendo 3DS"), ("nintendo", "switch"): ("switch", "Nintendo Switch"),
    ("virtual", "boy"): ("virtualboy", "Virtual Boy"), ("sega", "genesis"): ("megadrive", "Sega Genesis"),
    ("master", "system"): ("mastersystem", "Master System"), ("game", "gear"): ("gamegear", "Game Gear"),
    ("sega", "cd"): ("segacd", "Sega CD"), ("mega", "cd"): ("segacd", "Mega-CD"),
    ("neo", "geo"): ("neogeo", "Neo Geo"), ("neo", "geo", "pocket"): ("ngp", "Neo Geo Pocket"),
    ("pc", "engine"): ("pcengine", "PC Engine"),
    ("playstation", "portable"): ("psp", "PlayStation Portable"), ("ps", "vita"): ("vita", "PlayStation Vita"),
    ("playstation", "1"): ("psx", "PlayStation"), ("playstation", "2"): ("ps2", "PlayStation 2"),
    ("playstation", "3"): ("ps3", "PlayStation 3"), ("playstation", "4"): ("ps4", "PlayStation 4"),
    ("atari", "2600"): ("atari2600", "Atari 2600"), ("commodore", "64"): ("c64", "Commodore 64"),
    ("zx", "spectrum"): ("zxspectrum", "ZX Spectrum"),
    ("virtual", "console"): ("", "Virtual Console"), ("windows", "phone"): ("windowsphone", "Windows Phone"),
    ("xbox", "360"): ("xbox360", "Xbox 360"), ("xbox", "one"): ("xboxone", "Xbox One"),
    ("wii", "u"): ("wiiu", "Wii U"),
}
PHRASE_LENGTHS = sorted({len(k) for k in PLATFORM_PHRASES}, reverse=True)
# Systems that are not in the library's list, for naming them.
HOSTS = {"nds": "Nintendo DS", "3ds": "Nintendo 3DS", "wii": "Wii", "wiiu": "Wii U", "switch": "Switch",
         "ps3": "PlayStation 3", "ps4": "PlayStation 4", "ps5": "PlayStation 5", "vita": "PlayStation Vita",
         "xbox": "Xbox", "xbox360": "Xbox 360", "xboxone": "Xbox One", "windows": "Windows PC",
         "mac": "Mac", "linux": "Linux", "android": "Android", "ios": "iPhone and iPad",
         "blackberry": "BlackBerry", "windowsphone": "Windows Phone"}
# Hosts that re-release older systems' games, wrapped in their own package.
REHOSTS = {"wii", "wiiu", "3ds", "switch", "ps3", "ps4", "ps5", "vita", "psp", "xbox360", "xboxone",
           "windows", "mac", "linux", "android", "ios", "nds", "gba", "gamecube", "ps2", "psx", "xbox",
           "dreamcast", "saturn"}
# Words that say how a game is packaged: token -> (what it is, the host it implies, or "").
PACKAGES: dict[str, tuple[str, str]] = {
    "vc": ("Virtual Console", "wii"), "wad": ("Wii channel package (WAD)", "wii"),
    "xbla": ("Xbox Live Arcade", "xbox360"), "psn": ("PlayStation Network download", ""),
    "steam": ("Steam release", "windows"), "gog": ("GOG release", "windows"),
    "eshop": ("Nintendo eShop download", ""),
}
FORMATS = {
    "iso": "a disc image", "cso": "a compressed PSP disc image", "wbfs": "a Wii disc image",
    "nsp": "a Switch package", "xci": "a Switch cartridge image", "cia": "a 3DS package",
    "rom": "a ROM file", "unl": "unlicensed: made without the console maker's approval",
    "jb": "a copy for jailbroken consoles", "rf": "region free", "repack": "repacked, often smaller",
    "proper": "a corrected re-release", "nfofix": "a fixed info file", "dirfix": "a fixed folder name",
}
REGIONS = {
    "usa": "USA", "ntsc": "NTSC (America or Japan)", "eur": "Europe", "europe": "Europe", "pal": "PAL (Europe)",
    "jap": "Japan", "jpn": "Japan", "japan": "Japan", "world": "World", "kor": "Korea", "korea": "Korea",
    "asia": "Asia", "chn": "China", "china": "China", "ger": "Germany", "german": "German",
    "fra": "France", "french": "French", "spa": "Spain", "spanish": "Spanish", "ita": "Italy",
    "italian": "Italian", "aus": "Australia", "uk": "United Kingdom",
}
# Short region codes that are words too ("us"): read only in capitals or inside brackets.
SHORT_REGIONS = {"US": "USA", "EU": "Europe", "JP": "Japan", "U": "USA", "E": "Europe", "J": "Japan",
                 "W": "World", "UE": "USA and Europe", "JU": "Japan and USA", "JUE": "Japan, USA and Europe"}
NOT_GAME = [
    (re.compile(r"(?i)\bS\d{1,2}E\d{1,3}\b|\b(hdtv|web-?dl|webrip|bluray|brrip|dvdrip|x26[45]|h\.?26[45]|"
                r"hevc|\d{3,4}p)\b"), "film", "a TV episode or a film"),
    (re.compile(r"(?i)\b(ost|soundtrack|flac|mp3|320kbps)\b"), "music", "music"),
    (re.compile(r"(?i)\b(epub|mobi|pdf|ebook|magazine|cbr|cbz|doujinshi|artbook)\b|同人誌|画集|設定資料集"), "book",
     "a book, magazine or fan comic"),
]
ADDON = re.compile(r"(?i)\b(trainer|cheats?|crack(?:fix)?|crack[ ._-]?only|update|patch|dlc|keygen|"
                   r"unlocker|savegame|save[ ._-]?game)\b")
# Words that make a download several games. "Collection" and "anthology" alone are often one disc that
# holds several games (Sonic Mega Collection): a compilation, still one game to file.
COMPILATION = re.compile(r"(?i)\b(collection|anthology|compilation|classics)\b")
COLLECTION = re.compile(r"(?i)\b(pack|romset|rom[ ._-]?set|roms|rompack|complete[ ._-]set|"
                        r"full[ ._-]set|no[ ._-]?intro|redump|tosec|goodset|\d+[ ._-]?in[ ._-]?1|(?<!nintendo[ ._-])(?<!commodore[ ._-])\d{2,}[ ._-]games)\b")
# Platform words that are also words in game names ("Phantasy Star Genesis", "Switch 'n' Shoot"): read as a
# platform only after the name has ended, or when a tag or nothing follows.
AMBIGUOUS = {"genesis", "gen", "switch", "saturn", "jaguar", "lynx", "spectrum", "arcade", "vita", "win",
             "mac", "md", "zx", "famicom", "dreamcast", "amiga", "windows", "linux"}
# Words a release puts between a leading system and the game ("DOS.games.Daggerfall").
LEAD_FILLER = {"games", "game", "rom", "roms"}
# GoodTools marks in brackets: what each says about the dump.
GOODTOOLS = {"!": "a verified good dump", "b": "a bad dump", "h": "a hacked copy", "t": "a copy with a trainer",
             "p": "a pirate copy", "f": "a fixed copy", "a": "an alternate dump", "o": "an overdump",
             "T+Eng": "an English fan translation", "T-Eng": "an English fan translation"}
VERSION = re.compile(r"(?i)^v\d+(\.\d+)*$")
YEAR = re.compile(r"^(19[5-9]\d|20[0-4]\d)$")
GROUP = re.compile(r"-([A-Za-z0-9_]{2,24})$")
BRACKETS = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")
SPLIT = re.compile(r"[\s._]+")


def name_of(platform: str) -> str:
    s = systems.get(platform)
    return s.name if s else HOSTS.get(platform, platform)


def describe(title: str, wanted: str = "") -> dict:
    """What a release name says: its game's name and year, the system it was made for (origin) and
    the one it runs on (host), region, kind of download, file format, group, and a glossary of the
    acronyms read. `wanted`, the name searched for, keeps a first word that is a system's
    ("Wii Sports", "NES Remix") in the game's name."""
    raw = str(title or "").strip()
    rest = raw
    group = ""
    if not re.search(r"\s-\s", rest):  # "Game Boy - Comet Garden (World)" has no group
        m = GROUP.search(rest)
        if m and re.search(r"[._]", rest[:m.start()]):
            group, rest = m.group(1), rest[:m.start()]
        else:  # "Dragon Quest V USA NDS-XPA": spaces, but a tag then the group
            m = re.search(r"\s([^\s-]+)-([A-Za-z0-9_]{2,24})$", rest)
            if m and _is_tag(m.group(1)):
                group, rest = m.group(2), rest[:m.start(2) - 1]
    tags = [t.strip() for t in BRACKETS.findall(rest)]
    rest = BRACKETS.sub(" ", rest)
    glossary: dict[str, str] = {}
    origins: list[str] = []
    hosts: list[str] = []
    packages: list[str] = []
    formats: list[str] = []
    regions: list[str] = []
    year = None
    name_words: list[str] = []
    named = False  # the name ends at the first word that is a tag

    def platform(pid: str, word: str, meaning: str) -> None:
        if pid and systems.get(pid) and pid not in REHOSTS:
            origins.append(pid)
        elif pid:
            hosts.append(pid)
        if word.lower() != meaning.lower():
            glossary[word.upper() if len(word) <= 5 else word] = meaning

    # "System - Name": a No-Intro style prefix names the system.
    head = re.match(r"^(.{2,40}?)\s+-\s+(.+)$", rest)
    if head:
        sid = _system_named(head.group(1))
        if sid:
            (origins if sid not in REHOSTS else hosts).append(sid)
            rest = head.group(2)
    first = (SPLIT.split(wanted.strip()) or [""])[0].lower()
    words = []
    for w in SPLIT.split(rest):
        if not w or w == "-":
            continue
        glued = re.match(r"^((?:19[5-9]|20[0-4])\d)([A-Z][a-z].*)$", w)  # "1996Bethesda"
        if words and w.isdigit() and VERSION.match(words[-1]):  # "V1.1", split at its dot
            words[-1] += "." + w
        elif glued:
            words += [glued.group(1), glued.group(2)]
        else:
            words.append(w)
    lead_ok = not words or words[0].lower() != first  # "Wii Sports" asked for: Wii is its name
    i = 0
    while i < len(words):
        w = words[i].strip("-")
        lw = w.lower()
        n = _phrase_at(words, i)
        if n:
            pid, meaning = PLATFORM_PHRASES[tuple(x.strip("-").lower() for x in words[i:i + n])]
            if pid:
                platform(pid, " ".join(words[i:i + n]), meaning)
            else:
                packages.append(meaning)
            named, i = named or bool(name_words), i + n  # a system named before the game's name
            continue
        tagged = True
        if lw in PACKAGES:
            what, host = PACKAGES[lw]
            packages.append(what)
            glossary[w.upper()] = what
            if host:
                hosts.append(host)
        elif lw in PLATFORM_WORDS and (named or (i > 0 and (lw not in AMBIGUOUS or _tag_follows(words, i)))
                                       or (i == 0 and lw not in AMBIGUOUS and len(words) > 1 and lead_ok)):
            platform(PLATFORM_WORDS[lw][0], w, PLATFORM_WORDS[lw][1])
        elif lw in LEAD_FILLER and not name_words and (origins or hosts):
            pass  # "DOS.games.Daggerfall": the word after a leading system is not the game's
        elif lw in FORMATS:
            formats.append(FORMATS[lw])
            glossary[w.upper()] = FORMATS[lw]
        elif lw in REGIONS and (lw != "world" or named):
            regions.append(REGIONS[lw])
            if lw not in ("usa", "europe", "japan", "world", "korea", "china", "asia"):
                glossary[w.upper()] = REGIONS[lw]
        elif VERSION.match(w) and name_words:
            formats.append(f"version {w[1:]}")
        elif w in SHORT_REGIONS and len(w) <= 2 and (named or (name_words and _tag_follows(words, i))):
            regions.append(SHORT_REGIONS[w])
        elif re.fullmatch(r"(?i)multi\d*", w):
            regions.append("several languages")
            glossary[w.upper()] = "several languages" + (f" ({w[5:]})" if w[5:] else "")
        elif YEAR.match(w) and name_words:
            year = int(w)
        else:
            tagged = False
        if tagged:
            named = named or bool(name_words)
        elif not named:
            name_words.append(w)
        i += 1
    for t in tags:  # "(USA, Europe)", "(U)", "(Rev 1)", "[!]"
        mark = re.sub(r"\d+$", "", t) if t not in GOODTOOLS else t
        if mark in GOODTOOLS:
            formats.append(GOODTOOLS[mark])
            glossary[f"[{t}]"] = GOODTOOLS[mark]
            continue
        if re.fullmatch(r"(?i)rev\s*\w+|v\d+(\.\d+)*", t):
            formats.append("revision " + re.sub(r"(?i)^rev\s*", "", t))
            continue
        for part in re.split(r"\s*,\s*", t):
            if part.lower() in PLATFORM_WORDS:
                platform(PLATFORM_WORDS[part.lower()][0], part, PLATFORM_WORDS[part.lower()][1])
            elif part in SHORT_REGIONS:
                regions.append(SHORT_REGIONS[part])
            elif part.lower() in REGIONS:
                regions.append(REGIONS[part.lower()])
            elif YEAR.match(part) and not year:
                year = int(part)
    kind, kind_says = "game", ""
    for pattern, k, says in NOT_GAME:
        if pattern.search(raw):
            kind, kind_says = k, says
            break
    if kind == "game" and ADDON.search(raw):
        kind, kind_says = "addon", "an add-on (trainer, crack, update or DLC), not the game"
    if kind == "game" and COLLECTION.search(raw):
        kind, kind_says = "collection", "several games in one download"
    elif kind == "game" and COMPILATION.search(raw):
        kind, kind_says = "compilation", "a compilation: several games sold as one"
    hosts = list(dict.fromkeys(hosts))
    origin = next(iter(dict.fromkeys(origins)), "")
    if not origin and len(hosts) > 1:
        # "Crash.Bandicoot.PSX.PSN.PS3": a library system next to a later host is the game's own.
        own = [h for h in hosts if systems.get(h)]
        later = [h for h in hosts if not systems.get(h)]
        if own and later:
            origin = own[0]
    host = next((h for h in hosts if h != origin), "")
    if packages and not host and "Virtual Console" in packages:
        host = "wii"
    if origin and not host and len(set(origins)) > 1:
        host = next(o for o in dict.fromkeys(origins) if o != origin)
    return {
        "name": " ".join(name_words).strip(" -") or raw,
        "year": year,
        "origin": origin, "host": host,
        "origin_name": name_of(origin) if origin else "",
        "host_name": name_of(host) if host else "",
        "package": " and ".join(dict.fromkeys(packages)),
        "regions": list(dict.fromkeys(regions)),
        "formats": list(dict.fromkeys(formats)),
        "kind": kind, "kind_says": kind_says,
        "group": group,
        "glossary": [{"word": k, "means": v} for k, v in glossary.items()],
    }


def _is_tag(word: str) -> bool:
    lw = word.strip("-").lower()
    return (lw in PLATFORM_WORDS or lw in PACKAGES or lw in FORMATS or lw in REGIONS
            or word in SHORT_REGIONS or bool(YEAR.match(lw)) or bool(VERSION.match(lw)) or bool(re.fullmatch(r"multi\d*", lw)))


def _phrase_at(words: list[str], i: int) -> int:
    """How many words from `i` make a platform's name of several words, or 0."""
    for n in PHRASE_LENGTHS:
        if i + n <= len(words) and tuple(w.strip("-").lower() for w in words[i:i + n]) in PLATFORM_PHRASES:
            return n
    return 0


def _tag_follows(words: list[str], i: int) -> bool:
    """Whether the words after `i` are all tags (or there are none): the name has ended."""
    return all(_is_tag(w) for w in words[i + 1:])


def _system_named(text: str) -> str:
    """The system a No-Intro style prefix ("Nintendo - Game Boy", "Game Boy") names, if any."""
    key = re.sub(r"[^a-z0-9]+", "", text.lower())
    for s in systems.SYSTEMS:
        for n in (s.name, *s.name.split(" / "), s.dat, *(s.dat.split(" - ")[1:] if s.dat else ())):
            if n and re.sub(r"[^a-z0-9]+", "", n.lower()) == key:
                return s.id
    for phrase, (pid, _m) in PLATFORM_PHRASES.items():
        if pid and key == "".join(phrase):
            return pid
    return PLATFORM_WORDS.get(key, ("", ""))[0]


# A verdict's place in the list: what can be filed first.
ORDER = {"fits": 0, "unknown": 1, "collection": 2, "package": 3, "other": 4, "addon": 5}


def verdict(about: dict, sid: str, large: bool = False, size: int = 0) -> tuple[str, str]:
    """What the release is for the system `sid` the game was asked on: fits (one game for it),
    collection, package (its game, wrapped for another system), other (another system's), unknown
    (the name names no system) or addon. With a plain-language sentence."""
    want = name_of(sid)
    origin, host = about["origin"], about["host"]
    where = about["host_name"] + (f" ({about['package']})" if about["package"] else "")
    if about["kind"] == "addon":
        return "addon", f"{about['kind_says'][0].upper()}{about['kind_says'][1:]}."
    if about["kind"] in ("film", "music", "book"):
        return "addon", f"Not a game: {about['kind_says']}."
    if not origin and about["package"] and host != sid:
        return "package", (f"An older game in a {where} package; the name doesn't say which system it came "
                           "from. Liner Notes can't take the game out of it, so it can't file this.")
    if origin == sid and host and host != sid:
        return "package", (f"The {want} game inside a {where} package. Liner Notes can't take the game "
                           "out of it, so it can't file this.")
    if origin != sid and host == sid and origin:
        return "package", f"A {about['origin_name']} game re-released for {want}."
    runs_on = host or origin
    if runs_on and runs_on != sid:
        return "other", f"For {name_of(runs_on)}, not {want}."
    if large and about["kind"] != "collection" and not runs_on:
        # Far past any one game of the system, and not called a pack: most often another system's
        # release of a game of that name (a DS remake, a PC game).
        mb = f" ({size / (1 << 20):,.0f} MB)" if size else ""
        return "other", (f"Far bigger than any {want} game{mb}: most likely another system's, "
                         "or several games.")
    if about["kind"] == "collection" or large:
        return "collection", (f"Several {want} games in one download. Once it arrives, Liner Notes asks "
                              "which one you wanted.")
    regions = f", {', '.join(about['regions'])}" if about["regions"] else ""
    if not runs_on:
        return "unknown", f"The name doesn't say which system it is for{regions and ' (' + regions[2:] + ')'}."
    if about["kind"] == "compilation":
        return "fits", f"One {want} release holding several games{regions}."
    return "fits", f"One {want} game{regions}."
