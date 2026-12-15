import unittest

from linernotes import releases


def about(title, sid):
    a = releases.describe(title)
    return a, releases.verdict(a, sid)[0]


class DescribeTest(unittest.TestCase):
    def test_a_virtual_console_package_keeps_its_game_and_its_host_apart(self):
        a, v = about("Golden.Axe.III.USA.SMD.VC.WII-P2P", "megadrive")
        self.assertEqual((a["name"], a["origin"], a["host"], a["package"], a["regions"], a["group"]),
                         ("Golden Axe III", "megadrive", "wii", "Virtual Console", ["USA"], "P2P"))
        self.assertEqual(v, "package")  # the Mega Drive game, but in a package Liner Notes can't open
        words = {g["word"]: g["means"] for g in a["glossary"]}
        self.assertTrue(words["SMD"].startswith("Sega Mega Drive"))
        self.assertEqual((words["VC"], words["WII"]), ("Virtual Console", "Nintendo Wii"))
        self.assertEqual(about("Golden.Axe.III.Europe.SMD.Virtual.Console", "megadrive")[0]["host"], "wii")
        # A package that doesn't name the game's own system is still a package, not "for Wii".
        self.assertEqual(about("Golden.Axe.III.USA.VC.Wii-OneUp", "megadrive")[1], "package")

    def test_systems_regions_and_kinds(self):
        cases = {
            ("Sonic.The.Hedgehog.Genesis", "megadrive"): ("Sonic The Hedgehog", "fits"),
            ("Altered Beast (Genesis)", "megadrive"): ("Altered Beast", "fits"),
            ("Game Boy - Comet Garden (World)", "gb"): ("Comet Garden", "fits"),
            ("Lumines.USA.PSP-PLAYASiA", "psp"): ("Lumines", "fits"),
            ("Super.Mario.World.SNES.ROM", "snes"): ("Super Mario World", "fits"),  # "World" is the name here
            ("Super Mario World (USA)", "snes"): ("Super Mario World", "unknown"),
            ("Sonic.Mega.Collection.NGC.USA-WAR3X", "gamecube"): ("Sonic Mega Collection", "fits"),
            ("No-Intro Sega Mega Drive Genesis 2023 Romset", "megadrive"): (None, "collection"),
            ("Crash.Bandicoot.PSX.PSN.PS3", "psx"): ("Crash Bandicoot", "package"),
            ("Golden.Axe.Beast.Rider.EUR.JB.PS3-AGENCY", "megadrive"): ("Golden Axe Beast Rider", "other"),
            # Systems that are hosts of re-releases and have games of their own too.
            ("Golden.Axe.Beast.Rider.EUR.JB.PS3-AGENCY", "ps3"): ("Golden Axe Beast Rider", "fits"),
            ("Zelda.Twilight.Princess.USA.WII-GRP", "wii"): ("Zelda Twilight Princess", "fits"),
            ("Mario.Kart.DS.EUR.NDS-XPA", "nds"): ("Mario Kart DS", "fits"),
            ("Plants vs Zombies v6 0 0 Android rar", "psp"): (None, "other"),
            ("Plants vs Zombies 2 iPhone iPad", "psp"): ("Plants vs Zombies 2", "other"),
            ("Plants Vs Zombies Replanted Plus 6 Trainer-RazorDOX-FTP", "psp"): (None, "addon"),
            ("Golden Axe 1990 EN - Commodore Amiga", "megadrive"): ("Golden Axe", "other"),
            ("Phantasy Star Genesis Remake", "megadrive"): ("Phantasy Star Genesis Remake", "unknown"),
            # "64 Games" is the system's name, not a count of games.
            ("Nintendo 64 Games - Legend of Zelda The - Ocarina of Time USA", "n64"):
                ("Legend of Zelda The Ocarina of Time", "fits"),
            ("Nintendo 64 Games Collection 250 Games", "n64"): (None, "collection"),
            ("Gameboy Advanced Pokemon Leaf Green Version U V1 1", "gb"): ("Pokemon Leaf Green Version", "other"),
            ("Gameboy Advanced - Pokemon - Leaf Green Version U V1.1", "gba"): ("Pokemon Leaf Green Version", "fits"),
            ("Pokemon.Crystal.Game.Boy.Color.USA", "gbc"): ("Pokemon Crystal", "fits"),
            ("Pokemon.Red.Game.Boy.USA", "gb"): ("Pokemon Red", "fits"),
            ("Super Nintendo Donkey Kong Country USA", "snes"): ("Donkey Kong Country", "fits"),
        }
        for (title, sid), (name, verdict) in cases.items():
            a, v = about(title, sid)
            self.assertEqual(v, verdict, title)
            if name:
                self.assertEqual(a["name"], name, title)

    def test_tags_in_brackets(self):
        a = releases.describe("Golden Axe III (J) [!]")
        self.assertEqual((a["regions"], a["formats"]), (["Japan"], ["a verified good dump"]))
        self.assertEqual(releases.describe("Tetris (World) (Rev 1)")["formats"], ["revision 1"])
        self.assertEqual(releases.describe("Crash.Bandicoot.PSX.PAL.MULTi5-PSXPAL")["regions"],
                         ["PAL (Europe)", "several languages"])

    def test_a_system_named_first_and_a_version(self):
        a = releases.describe("Gameboy Advanced Pokemon Leaf Green Version U V1 1")
        self.assertEqual((a["origin"] or a["host"], a["regions"], a["formats"]), ("gba", ["USA"], ["version 1.1"]))
        self.assertEqual(releases.describe("Mega Man V USA")["name"], "Mega Man V")
        a = releases.describe("DOS.games.Elder.Scrolls.The.Daggerfall.1996Bethesda.Softworks", "Daggerfall")
        self.assertEqual((a["name"], a["origin"], a["year"]), ("Elder Scrolls The Daggerfall", "dos", 1996))
        # A first word that is a system's stays in the name of a game asked for by it.
        self.assertEqual(releases.describe("Wii Sports USA", "Wii Sports")["name"], "Wii Sports")
        self.assertEqual(releases.describe("GBA Pokemon Emerald USA", "Pokemon Emerald")["origin"] or
                         releases.describe("GBA Pokemon Emerald USA", "Pokemon Emerald")["host"], "gba")

    def test_films_and_music_are_not_games(self):
        self.assertEqual(releases.describe("Golden.Axe.S01E06.iTALiAN.1080p.WEB.H264-CHEOPE")["kind"], "film")
        self.assertEqual(releases.describe("Comet Garden OST FLAC")["kind"], "music")


if __name__ == "__main__":
    unittest.main()
