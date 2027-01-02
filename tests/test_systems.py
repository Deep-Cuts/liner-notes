import unittest

from linernotes import systems


class SystemsTest(unittest.TestCase):
    def test_nothing_still_on_sale_is_a_system(self):
        held = {s.id for s in systems.SYSTEMS} | set(systems.ALIASES)
        self.assertFalse(held & systems.NOT_YET)

    def test_the_retired_generation_joined_with_its_own_folders(self):
        for folder, sid in {"nds": "nds", "dsi": "nds", "3ds": "3ds", "wii": "wii", "wiiu": "wiiu",
                            "psvita": "vita", "ps3": "ps3", "xbox": "xbox", "xbox360": "xbox360"}.items():
            self.assertEqual(systems.canonical(folder), sid, folder)

    def test_arcade_board_folders_map_to_arcade(self):
        for folder in ("naomi", "naomi2", "atomiswave", "systemsp", "model2", "model3", "triforce", "aleck64"):
            self.assertEqual(systems.canonical(folder), "arcade", folder)
            self.assertIn(folder, systems.KNULLI_FOLDERS, folder)

    def test_variants_picture_disc_captures_live_under_their_machine(self):
        # check-masters refused a month's publish for ids no system or folder named (2027-01-01)
        for folder, sid in {"msx2+": "msx", "msxturbor": "msx", "n64dd": "n64", "satellaview": "snes",
                            "sufami": "snes", "supergrafx": "pcengine", "pcenginecd": "pcengine",
                            "amigacdtv": "amiga"}.items():
            self.assertEqual(systems.canonical(folder), sid, folder)


if __name__ == "__main__":
    unittest.main()
