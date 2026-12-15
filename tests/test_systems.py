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


if __name__ == "__main__":
    unittest.main()
