import unittest

from linernotes import further, systems
from linernotes.wiki import wikidata


def ids(**kw):
    return {"identifiers": kw}


def labels(out):
    return [s["label"] for g in out["groups"] for s in g["sites"]]


class GoFurther(unittest.TestCase):
    def test_a_site_shows_only_on_the_systems_it_covers(self):
        data = ids(P4816="172", P4671="3258", P4846="989", P4705="0005865", P4847="699", P11688="89701")
        self.assertEqual(labels(further.links(data, "c64", "X")), ["Lemon 64", "MobyGames"])
        self.assertEqual(labels(further.links(data, "amiga", "X")), ["Hall of Light", "Lemon Amiga", "MobyGames"])
        self.assertEqual(labels(further.links(data, "zxspectrum", "X")), ["Spectrum Computing", "MobyGames"])
        self.assertEqual(labels(further.links(data, "amstradcpc", "X")), ["CPC-Power", "MobyGames"])
        self.assertEqual(labels(further.links(data, "nes", "X")), ["MobyGames"])

    def test_groups_in_order_and_a_machines_own_sites_first(self):
        data = ids(P14470="Games/Rick_Dangerous", P4846="780", P4671="2064", P12225="RickDangerous",
                   P6783="rick_dangerous", P11688="1")
        out = further.links(data, "amiga", "Rick Dangerous")
        self.assertEqual([g["id"] for g in out["groups"]], ["story", "versions", "running", "playing"])
        self.assertEqual([s["label"] for s in out["groups"][0]["sites"]], ["Hall of Light", "Lemon Amiga", "Giant Bomb"])
        self.assertEqual(out["groups"][0]["label"], "Its story and reviews")
        self.assertEqual(out["groups"][0]["sites"][2]["url"], "https://giantbomb.com/wiki/Games/Rick_Dangerous")
        for g in out["groups"]:
            for s in g["sites"]:
                self.assertTrue(s["about"].endswith("."), s)

    def test_searches_only_where_a_site_has_no_id(self):
        out = further.links(None, "zxspectrum", "Head over Heels: The Remake & More")
        self.assertEqual(out["groups"], [])
        urls = {s["label"]: s["url"] for s in out["searches"]}
        self.assertEqual(list(urls), ["MobyGames", "Spectrum Computing", "ZXInfo", "The Cutting Room Floor"])
        self.assertEqual(urls["MobyGames"], "https://www.mobygames.com/search/?q=Head%20over%20Heels%3A%20"
                                            "The%20Remake%20%26%20More")
        out = further.links(ids(P4705="0002259", P1933="head-over-heels"), "zxspectrum", "Head over Heels")
        self.assertEqual([s["label"] for s in out["searches"]], ["The Cutting Room Floor"])
        # The former MobyGames id stands in when the current one is missing.
        self.assertIn("https://www.mobygames.com/game/head-over-heels",
                      [s["url"] for g in out["groups"] for s in g["sites"]])

    def test_the_current_id_wins_over_the_former_one(self):
        out = further.links(ids(P11688="89701", P1933="spacewar__"), "pdp1", "Spacewar!")
        self.assertEqual([s["url"] for g in out["groups"] for s in g["sites"]], ["https://www.mobygames.com/game/89701"])

    def test_no_site_that_hands_out_games(self):
        props = set(further.PROPS)
        for prop in ("P12652", "P4962", "P12267", "P4917", "P7853", "P7852", "P5247"):  # downloads, or a former scheme
            self.assertNotIn(prop, props)
        everything = ids(P12652="f3n", P4962="626", P12267="5", P4917="280")
        for s in systems.SYSTEMS:
            out = further.links(everything, s.id, "X")
            self.assertEqual(out["groups"], [], s.id)
            self.assertNotIn("abandon", " ".join(x["url"] for x in out["searches"]).lower())

    def test_every_site_is_sound(self):
        known = {s.id for s in systems.SYSTEMS}
        groups = {g for g, _ in further.GROUPS}
        for s in further.SITES:
            self.assertIn(s.group, groups, s.label)
            self.assertTrue(s.url.startswith("https://") and s.url.count("{}") == 1, s.label)
            self.assertLessEqual(s.fits or set(), known, s.label)
            self.assertNotIn("\u2014", s.about)
            self.assertNotIn("\u2013", s.about)
        self.assertTrue(20 <= len(further.SITES) <= 32)

    def test_an_id_per_platform_leads_to_this_systems_page(self):
        data = {"identifiers": {"P4769": "563390"}, "identifiers_on": {"P4769": {"Q172742": "563390", "Q186437": "585672"}}}
        gb = systems.get("gb").platforms
        self.assertEqual(further.links(data, "gb", "X", gb)["groups"][0]["sites"][0]["url"],
                         "https://gamefaqs.gamespot.com/-/585672-")
        self.assertEqual(further.links(data, "megadrive", "X", systems.get("megadrive").platforms)["groups"][0]["sites"][0]["url"],
                         "https://gamefaqs.gamespot.com/-/563390-")

    def test_ids_are_quoted_into_the_link(self):
        out = further.links(ids(P6337="FTL:_Faster Than Light"), "dos", "X")
        self.assertEqual(out["groups"][0]["sites"][0]["url"], "https://www.pcgamingwiki.com/wiki/FTL:_Faster%20Than%20Light")


class Identifiers(unittest.TestCase):
    def snak(self, value, rank="normal", platform=None):
        st = {"rank": rank, "mainsnak": {"datavalue": {"type": "string", "value": value}}}
        if platform:
            st["qualifiers"] = {"P400": [{"datavalue": {"value": {"id": platform}}}]}
        return st

    def test_kept_preferred_first_never_deprecated_and_per_platform(self):
        ent = {"claims": {
            "P4816": [self.snak("1", "deprecated"), self.snak("172")],
            "P4769": [self.snak("563390", platform="Q172742"), self.snak("585672", "preferred", "Q186437")],
            "P12652": [self.snak("f3n")],  # My Abandonware: not kept
        }}
        _facts, _refs, kept = wikidata.facts_of(ent)
        self.assertEqual(kept, {"P4816": "172", "P4769": "585672"})
        self.assertEqual(wikidata.identifiers_on(ent), {"P4769": {"Q172742": "563390", "Q186437": "585672"}})


if __name__ == "__main__":
    unittest.main()
