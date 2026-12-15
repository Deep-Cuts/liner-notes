import json
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import corrections, dumps, history, library, names, newitem
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import SCHEMA, Store
from linernotes.web import server
from test_library import make_library

PVZ, LUMINES, DAXTER = "Q1000", "Q2000", "Q3000"


class PspWiki:
    """Wikidata's PSP catalogue as it stood when it filed Plants vs. Zombies under the PSP: `games`
    is {qid: (label, year, released, kind class)}, changed between reads."""

    def __init__(self, games):
        self.games = games

    def json(self, url, params=None, data=None, retry=None):
        if "?places" in params["query"]:
            return {"results": {"bindings": []}}
        rows = []
        for qid, (label, year, released, kind) in self.games.items():
            b = {"item": {"value": f"http://www.wikidata.org/entity/{qid}"}, "label": {"value": label},
                 "year": {"value": str(year)}}
            if released:
                b["dates"] = {"value": f"{released}/11"}
            if kind:
                b["kind"] = {"value": f"http://www.wikidata.org/entity/{kind}"}
            rows.append(b)
        return {"results": {"bindings": rows}}


GAMES = {PVZ: ("Plants vs. Zombies", 2009, "2009-05-05", ""),
         LUMINES: ("Lumines", 2004, "2004-12-12", ""),
         DAXTER: ("Daxter", 2006, "2006-03-14", "Q61475894")}  # filed as unreleased


class CatalogTest(unittest.TestCase):
    """Corrections of Wikidata games (corrections.apply_catalog): applied at once, put back on undo,
    and applied again after every catalogue read, dump build and join."""

    def setUp(self):
        self.st = Store(":memory:")
        self.addCleanup(self.st._memory.close)
        self.wiki = PspWiki(dict(GAMES))
        history.refresh_catalog(self.st, self.wiki, "psp")

    def read_again(self):
        history.refresh_catalog(self.st, self.wiki, "psp", since=time.time() + 1)

    def row(self, qid):
        return self.st.one("SELECT label, aliases, year, kind, released, fixed FROM catalog "
                           "WHERE system = 'psp' AND qid = ?", (qid,))

    def offered(self):
        return {r["qid"] for r in self.st.all("SELECT qid FROM catalog WHERE COALESCE(kind, '') = ''")}

    def state(self, cid):
        return self.st.one("SELECT state FROM corrections WHERE id = ?", (cid,))["state"]

    def test_not_on_hides_the_game_and_survives_a_catalogue_read(self):
        out = corrections.save(self.st, "psp", "not_on", PVZ, evidence="https://www.mobygames.com/")
        c = out["correction"]
        self.assertEqual((c["source"], c["kind"], c["subject"], c["value"], c["state"]),
                         ("yours", "not_on", PVZ, "", ""))
        self.assertEqual(self.row(PVZ)["kind"], "elsewhere")
        self.assertEqual(json.loads(self.row(PVZ)["fixed"]), {"kind": ""})
        self.assertEqual(self.offered(), {LUMINES})  # Daxter is unreleased
        self.read_again()
        self.assertEqual(self.row(PVZ)["kind"], "elsewhere")
        self.assertEqual(self.offered(), {LUMINES})
        corrections.undo(self.st, c["id"])
        self.assertEqual((self.row(PVZ)["kind"], self.row(PVZ)["fixed"]), ("", "{}"))
        self.assertEqual(self.offered(), {PVZ, LUMINES})
        logged = [e["message"] for e in self.st.events() if e["kind"] == "corrections"]
        self.assertEqual(logged, [
            "Took back the correction of Plants vs. Zombies (PlayStation Portable): never came out on the "
            "PlayStation Portable.",
            "Corrected Plants vs. Zombies (PlayStation Portable): never came out on the PlayStation Portable."])

    def test_name_kind_and_year_and_what_they_replaced(self):
        name = corrections.save(self.st, "psp", "name", LUMINES, "Lumines: Puzzle Fusion")["correction"]
        corrections.save(self.st, "psp", "year", LUMINES, "2005")
        corrections.save(self.st, "psp", "kind", DAXTER, "sold")
        r = self.row(LUMINES)
        self.assertEqual((r["label"], r["year"], r["released"]), ("Lumines: Puzzle Fusion", 2005, ""))
        self.assertEqual(json.loads(r["aliases"]), ["Lumines: Puzzle Fusion", "Lumines"])
        self.assertEqual(json.loads(r["fixed"]), {"label": "Lumines", "aliases": '["Lumines"]', "year": 2004,
                                                  "released": "2004-12-12"})
        self.assertEqual(self.row(DAXTER)["kind"], "")
        self.assertIn(DAXTER, self.offered())
        # The same pass again changes nothing: it puts back, then applies again.
        with self.st.connect() as db:
            corrections.apply(db, "psp")
        self.assertEqual(self.row(LUMINES), r)
        self.read_again()
        self.assertEqual(self.row(LUMINES), r)
        corrections.undo(self.st, name["id"])
        r = self.row(LUMINES)
        self.assertEqual((r["label"], r["aliases"], r["year"]), ("Lumines", '["Lumines"]', 2005))
        self.assertEqual(json.loads(r["fixed"]), {"year": 2004, "released": "2004-12-12"})

    def test_a_second_of_the_same_kind_replaces_the_first_and_not_on_replaces_kind(self):
        first = corrections.save(self.st, "psp", "year", LUMINES, "2005")["correction"]
        out = corrections.save(self.st, "psp", "year", LUMINES, "2006")
        self.assertEqual([c["id"] for c in out["replaced"]], [first["id"]])
        self.assertEqual(self.row(LUMINES)["year"], 2006)
        corrections.save(self.st, "psp", "kind", PVZ, "hack")
        out = corrections.save(self.st, "psp", "not_on", PVZ)
        self.assertEqual([(c["kind"], c["value"]) for c in out["replaced"]], [("kind", "hack")])
        self.assertEqual(self.st.one("SELECT COUNT(*) AS n FROM corrections")["n"], 2)
        self.assertEqual(self.row(PVZ)["kind"], "elsewhere")

    def test_waiting_and_agrees(self):
        gone = corrections.save(self.st, "psp", "not_on", PVZ)["correction"]
        later = corrections.save(self.st, "psp", "name", "Q4000", "Patapon")["correction"]
        self.assertEqual(self.state(later["id"]), "waiting")  # not in the catalogue yet
        self.wiki.games["Q4000"] = ("Patapon (video game)", 2007, "", "")
        del self.wiki.games[PVZ]  # Wikidata took the PSP off it
        self.read_again()
        self.assertEqual(self.state(later["id"]), "")
        self.assertEqual(self.row("Q4000")["label"], "Patapon")
        self.assertEqual(self.state(gone["id"]), "agrees")  # kept: Wikidata can be edited back
        self.wiki.games[PVZ] = GAMES[PVZ]
        self.read_again()
        self.assertEqual((self.state(gone["id"]), self.row(PVZ)["kind"]), ("", "elsewhere"))
        sold = corrections.save(self.st, "psp", "kind", LUMINES, "sold")["correction"]
        self.assertEqual((self.state(sold["id"]), self.row(LUMINES)["fixed"]), ("agrees", "{}"))
        # A system whose catalogue was never read: its corrections wait.
        c = corrections.save(self.st, "vita", "not_on", PVZ)["correction"]
        self.assertEqual(c["state"], "waiting")

    def test_yours_win_over_the_shared_list_and_set_one_aside(self):
        with self.st.connect() as db:
            db.execute("INSERT INTO corrections(source, system, kind, subject, value, ref, at) "
                       "VALUES('shared', 'psp', 'name', ?, 'Lumines (Shared)', '#12', 1)", (LUMINES,))
            corrections.apply(db, "psp")
        self.assertEqual(self.row(LUMINES)["label"], "Lumines (Shared)")
        mine = corrections.save(self.st, "psp", "name", LUMINES, "Lumines: Puzzle Fusion")["correction"]
        self.assertEqual(self.row(LUMINES)["label"], "Lumines: Puzzle Fusion")
        corrections.undo(self.st, mine["id"])
        self.assertEqual(self.row(LUMINES)["label"], "Lumines (Shared)")  # the shared fix comes back
        with self.st.connect() as db:
            db.execute("INSERT INTO corrections(source, system, kind, subject, aside, at) "
                       "VALUES('yours', 'psp', 'name', ?, 1, 2)", (LUMINES,))
            corrections.apply(db, "psp")
        self.assertEqual(self.row(LUMINES)["label"], "Lumines")
        # Yours that agrees with Wikidata still beats the shared list's.
        corrections.save(self.st, "psp", "name", LUMINES, "Lumines")
        self.assertEqual(self.row(LUMINES)["label"], "Lumines")
        with self.assertRaises(KeyError):  # the shared list's own are not yours to undo
            corrections.undo(self.st, self.st.one("SELECT id FROM corrections WHERE source = 'shared'")["id"])

    def test_survives_the_dump_build_and_the_join(self):
        corrections.save(self.st, "psp", "not_on", PVZ)
        corrections.save(self.st, "psp", "name", LUMINES, "Lumines: Puzzle Fusion")
        corrections.save(self.st, "psp", "year", LUMINES, "2005")
        want = {q: self.row(q) for q in (PVZ, LUMINES)}

        def dump(n, name):
            return {"sha1": f"{n:040x}", "name": name, "crc32": None, "size": None, "serial": "",
                    "region": dumps.region(name), "langs": "en", "flags": "", "source": "no-intro"}
        titles = [{"grp": g, "name": n, "sort_name": n.lower(), "year": 2005, "month": None, "developer": "",
                   "publisher": "", "genre": "", "kind": "", "dumps": [dump(i, f"{n} (USA)")], "parts": []}
                  for i, (g, n) in enumerate((("pvz", "Plants vs. Zombies"), ("lumines", "Lumines")), 1)]
        dumps._keep(self.st, "psp", titles, {})
        self.assertEqual({q: self.row(q) for q in want}, want)
        dumps.link(self.st, "psp")
        self.assertEqual({q: self.row(q) for q in want}, want)
        # The dump still joins the game said not to be here: the correction wins, and the pair can be
        # checked (dumped 1 beside kind elsewhere).
        self.assertEqual(self.st.one("SELECT dumped FROM catalog WHERE qid = ?", (PVZ,))["dumped"], 1)
        self.assertEqual(self.st.one("SELECT qid FROM titles WHERE name = 'Lumines'")["qid"], LUMINES)
        self.read_again()
        dumps.link(self.st, "psp")
        self.assertEqual({q: self.row(q) for q in want}, want)
        self.assertNotIn(PVZ, {r["qid"] for r in self.st.all(
            "SELECT qid FROM catalog WHERE COALESCE(kind, '') = '' AND dumped IS NOT 0")})

    def test_what_a_correction_may_say(self):
        bad = [("nowhere", "not_on", PVZ, ""), ("psp", "is", PVZ, LUMINES), ("psp", "not_on", "psp:" + "a" * 40, ""),
               ("psp", "not_on", "sha1:" + "a" * 40, ""), ("psp", "kind", PVZ, "great"), ("psp", "name", PVZ, " "),
               ("psp", "year", PVZ, "1800"), ("psp", "year", PVZ, "soon"), ("psp", "not_on", "Q0", "")]
        for args in bad:
            with self.subTest(args=args), self.assertRaises(ValueError):
                corrections.save(self.st, *args)
        self.assertEqual(corrections.check("psp", "name", PVZ, "  Plants  vs.  Zombies "), "Plants vs. Zombies")
        self.assertEqual(corrections.check("psp", "year", PVZ, 2010), "2010")
        self.assertEqual(corrections.check("psp", "not_on", PVZ, "anything"), "")


DAY = time.mktime((2026, 12, 15, 12, 0, 0, 0, 0, 0)) - time.timezone  # noon UTC, 15 December 2026
PSP = "Q170325"


def unlink(url):
    """The v1 commands a QuickStatements link opens with."""
    assert url.startswith(newitem.TOOL)
    return urllib.parse.unquote(url[len(newitem.TOOL):]).replace("||", "\n").replace("|", "\t")


class ShareTest(unittest.TestCase):
    """Share drafts a correction for the source that has it wrong, for the user's own browser and
    account: QuickStatements for Wikidata, a GitHub issue for the shared list. It sends nothing."""

    def setUp(self):
        self.st = Store(":memory:")
        self.addCleanup(self.st._memory.close)
        history.refresh_catalog(self.st, PspWiki(dict(GAMES)), "psp")

    def share(self, kind, subject, value="", evidence=""):
        cid = corrections.save(self.st, "psp", kind, subject, value, evidence)["correction"]["id"]
        return corrections.share(self.st, cid, "0.1.0", now=DAY)

    def test_not_on_takes_the_platform_away_with_no_reference(self):
        out = self.share("not_on", PVZ, evidence="Only on PSN as a Minis port: https://example.org/pvz.")
        w = out["wikidata"]
        self.assertEqual(w["commands"], f"-{PVZ}\tP400\t{PSP}")
        self.assertEqual(unlink(w["url"]), w["commands"])
        self.assertEqual((w["item"], w["reference"], w["whole"]), (PVZ, "", True))
        self.assertEqual(w["statements"], [{"change": "remove", "what": "Platform", "shown": f"PlayStation Portable ({PSP})"}])
        self.assertIsNone(out["report"])
        self.assertEqual((out["name"], out["correction"]["says"]), ("Plants vs. Zombies", "never came out on the PlayStation Portable"))

    def test_kinds_add_or_take_away_the_class_wikidata_reads(self):
        out = self.share("kind", PVZ, "hack", "Its title screen says so. https://example.org/hack).")
        self.assertEqual(out["wikidata"]["commands"],
                         f'{PVZ}\tP31\tQ64139617\tS854\t"https://example.org/hack"\tS813\t+2026-12-15T00:00:00Z/11')
        self.assertEqual(out["wikidata"]["reference"], "https://example.org/hack")
        self.assertIsNone(out["report"])
        out = self.share("kind", DAXTER, "sold")  # Wikidata files it as unreleased
        self.assertEqual(out["wikidata"]["commands"], f"-{DAXTER}\tP31\tQ61475894")
        self.assertIsNone(out["report"])
        out = self.share("kind", DAXTER, "unlicensed")  # the class can go; unlicensed is the list's
        self.assertEqual(out["wikidata"]["commands"], f"-{DAXTER}\tP31\tQ61475894")
        self.assertFalse(out["wikidata"]["whole"])
        self.assertIn("psp\tkind\tQ3000\tunlicensed\t\t\t2026-12-15", out["report"]["body"])
        self.assertIn("no class for unlicensed", out["note"])
        out = self.share("kind", LUMINES, "aftermarket")
        self.assertIsNone(out["wikidata"])
        self.assertIn("psp\tkind\tQ2000\taftermarket", out["report"]["line"])

    def test_name_and_year(self):
        out = self.share("name", LUMINES, "Lumines: Puzzle Fusion")
        self.assertEqual(out["wikidata"]["commands"], f'{LUMINES}\tLen\t"Lumines: Puzzle Fusion"\n{LUMINES}\tAen\t"Lumines"')
        self.assertEqual(out["name"], "Lumines")  # the source's name, not the correction's
        out = self.share("year", LUMINES, "2005", "https://example.org/lumines")
        self.assertEqual(out["wikidata"]["commands"], f'{LUMINES}\tP577\t+2005-00-00T00:00:00Z/9\tP400\t{PSP}'
                                                      f'\tS854\t"https://example.org/lumines"\tS813\t+2026-12-15T00:00:00Z/11')
        self.assertEqual(out["wikidata"]["statements"][0]["shown"], "2005, on the PlayStation Portable")

    def test_not_on_under_another_systems_platform_goes_to_the_shared_list(self):
        """A Game Boy game in the Game Boy Color's catalogue: Wikidata is right, the reading isn't."""
        self.st.run("INSERT INTO catalog(system, qid, label, aliases, year) VALUES('gbc', 'Q301', 'Lantern Moth', '[]', 1991)")
        self.st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gbc', 1, 1)")
        self.st.run("INSERT INTO items(qid, label, facts, fetched_at) VALUES('Q301', 'Lantern Moth', ?, 1)",
                    (json.dumps({"facts": {"P400": [{"id": "Q186437", "label": "Game Boy"}]}}),))
        cid = corrections.save(self.st, "gbc", "not_on", "Q301", evidence="My copy: SHA-1 " + "a" * 40 + ".")["correction"]["id"]
        out = corrections.share(self.st, cid, "0.1.0", now=DAY)
        self.assertIsNone(out["wikidata"])
        self.assertIn("under the Game Boy, not the Game Boy Color", out["note"])
        r = out["report"]
        self.assertEqual(r["line"], "gbc\tnot_on\tQ301\t\tMy copy: SHA-1 " + "a" * 40 + ".\t\t2026-12-15")
        self.assertEqual(r["title"], "Correction: Lantern Moth never came out on the Game Boy Color")
        url = urllib.parse.urlsplit(r["url"])
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "github.com", "/NathanielInman/liner-notes/issues/new"))
        q = urllib.parse.parse_qs(url.query)
        self.assertEqual((q["title"], q["labels"], q["body"]), ([r["title"]], ["corrections"], [r["body"]]))
        self.assertIn("```\n" + corrections.LIST_HEADER + "\n" + r["line"] + "\n```", r["body"])
        self.assertIn("https://www.wikidata.org/wiki/Q301", r["body"])
        self.assertIn("Liner Notes 0.1.0", r["body"])
        for other in (PVZ, LUMINES, DAXTER, "Q186437"):  # nothing of another game or item
            self.assertNotIn(other, r["body"])

    def test_dump_lists_and_only_yours(self):
        self.assertEqual(corrections.dump_lists(self.st, "psp"), [])
        self.st.run("INSERT INTO dumps(system, sha1, name, source, title) VALUES('psp', ?, 'Lumines (USA)', 'redump', 1)", ("b" * 40,))
        out = self.share("kind", LUMINES, "unreleased")
        self.assertEqual([(d["source"], d["name"]) for d in out["dumps"]], [("redump", "Redump")])
        self.assertEqual(corrections.of_game(self.st, "psp", LUMINES)["dump_lists"][0]["name"], "Redump")
        self.assertEqual(self.share("name", LUMINES, "Lumines!")["dumps"], [])  # only a kind points at the dumps
        with self.assertRaises(KeyError):
            corrections.share(self.st, 999)
        self.st.run("INSERT INTO corrections(source, system, kind, subject, value, at) VALUES('shared', 'psp', 'not_on', ?, '', 1)", (PVZ,))
        shared = self.st.one("SELECT id FROM corrections WHERE source = 'shared'")["id"]
        with self.assertRaises(KeyError):  # already the list's
            corrections.share(self.st, shared)

    def test_evidence_link(self):
        self.assertEqual(corrections.evidence_link("See https://example.org/a_(b), and more."), "https://example.org/a_(b")
        self.assertEqual(corrections.evidence_link("My copy: SHA-1 ffff."), "")


def day(at):
    return time.strftime("%Y-%m-%d", time.gmtime(at))


SHARED_PSP = "\n".join([corrections.LIST_HEADER,
                        f"psp\tnot_on\t{LUMINES}\t\tWikidata files it under the PS2\t#7\t2026-12-15"]) + "\n"


class ExportTest(unittest.TestCase):
    """Export and import (corrections.export, import_text): your corrections and set-asides in the
    shared list's format, read back the newer of two winning."""

    def setUp(self):
        self.st = Store(":memory:")
        self.addCleanup(self.st._memory.close)
        history.refresh_catalog(self.st, PspWiki(dict(GAMES)), "psp")

    def kinds(self, st):
        return {r["qid"]: r["kind"] or "" for r in st.all("SELECT qid, kind FROM catalog WHERE system = 'psp'")}

    def mine(self, st):
        return sorted((r["kind"], r["subject"], r["value"], bool(r["aside"]), day(r["at"])) for r in st.all(
            "SELECT * FROM corrections WHERE source = 'yours'"))

    def test_round_trip(self):
        corrections.save(self.st, "psp", "not_on", PVZ, evidence="https://www.mobygames.com/\nand\tmore")
        corrections.save(self.st, "psp", "name", DAXTER, "Daxter: The Lost Frontier")
        corrections.load_shared(self.st, "psp", SHARED_PSP)
        corrections.set_aside(self.st, self.st.one("SELECT id FROM corrections WHERE source = 'shared'")["id"])
        text = corrections.export(self.st, now=0)
        lines = text.splitlines()
        self.assertEqual(lines[0], corrections.LIST_HEADER)
        self.assertTrue(lines[1].startswith("# Your corrections, from Liner Notes on 1970-01-01."))
        today = day(time.time())
        self.assertEqual(sorted(lines[2:]), sorted([
            f"psp\tnot_on\t{PVZ}\t\thttps://www.mobygames.com/ and more\t\t{today}",
            f"psp\tname\t{DAXTER}\tDaxter: The Lost Frontier\t\t\t{today}",
            f"psp\taside:not_on\t{LUMINES}\t\t\t\t{today}"]))
        # The shared list reads the file too, leaving the set-aside out as a kind it doesn't know.
        rows, problems, unknown = corrections.read_list(text, "psp")
        self.assertEqual((len(rows), problems, unknown), (2, [], 1))

        other = Store(":memory:")
        self.addCleanup(other._memory.close)
        history.refresh_catalog(other, PspWiki(dict(GAMES)), "psp")
        corrections.load_shared(other, "psp", SHARED_PSP)
        self.assertEqual(self.kinds(other)[LUMINES], "elsewhere")
        preview = corrections.import_text(other, text, preview=True)
        self.assertEqual((preview["lines"], preview["new"], preview["said"]), (3, 3, "3 corrections: 3 new."))
        self.assertEqual(self.mine(other), [])  # a preview saves nothing
        out = corrections.import_text(other, text)
        self.assertEqual((out["new"], out["systems"]), (3, ["psp"]))
        self.assertEqual(self.mine(other), self.mine(self.st))
        self.assertEqual(self.kinds(other), self.kinds(self.st))
        self.assertEqual(self.kinds(other)[LUMINES], "")  # set aside
        self.assertEqual(other.one("SELECT label FROM catalog WHERE qid = ?", (DAXTER,))["label"],
                         "Daxter: The Lost Frontier")
        again = corrections.import_text(other, text)
        self.assertEqual((again["same"], again["new"], again["systems"]), (3, 0, []))
        self.assertEqual(again["said"], "3 corrections: 3 already here.")

    def test_the_newer_wins(self):
        mine = corrections.save(self.st, "psp", "year", PVZ, "2010")["correction"]
        self.st.run("UPDATE corrections SET at = ? WHERE id = ?", (time.time() - 10 * 86400, mine["id"]))
        corrections.save(self.st, "psp", "kind", LUMINES, "hack")
        head = corrections.LIST_HEADER
        file = "\n".join([head,
                          f"psp\tyear\t{PVZ}\t2011\t\t\t{day(time.time())}",  # newer than yours
                          f"psp\tnot_on\t{LUMINES}\t\t\t\t{day(time.time() - 30 * 86400)}",  # older than your kind
                          f"psp\tname\t{DAXTER}\tDaxter Lost\t\t\t2026-01-01",
                          f"psp\tname\t{DAXTER}\tDaxter Found\t\t\t2026-02-01",  # the newer of two in the file replaces it
                          f"gba\tnot_on\tQ9\t\t\t\t2026-02-01",  # a system not read yet
                          "psp\tsoon\tQ9\t\t\t\t2026-02-01",  # a kind of a later version
                          "psp\tyear\tQ9\tlater\t\t\t2026-02-01"]) + "\n"
        out = corrections.import_text(self.st, file)
        self.assertEqual({k: out[k] for k in ("lines", "new", "newer", "older", "waiting", "skipped", "unknown")},
                         {"lines": 5, "new": 2, "newer": 2, "older": 1, "waiting": 1, "skipped": 1, "unknown": 1})
        self.assertEqual(out["said"], "5 corrections: 2 new, 2 newer than yours, 1 older than yours, left out, "
                         "1 for a system not read yet, 1 that would not read, 1 of a kind this version doesn't know.")
        self.assertEqual(self.st.one("SELECT year FROM catalog WHERE qid = ?", (PVZ,))["year"], 2011)
        self.assertEqual(self.kinds(self.st)[LUMINES], "hack")
        self.assertEqual(self.st.one("SELECT label FROM catalog WHERE qid = ?", (DAXTER,))["label"], "Daxter Found")
        self.assertEqual(self.st.one("SELECT state FROM corrections WHERE system = 'gba'")["state"], "waiting")
        # A newer not_on replaces your kind, as saving it would.
        out = corrections.import_text(self.st, f"{head}\npsp\tnot_on\t{LUMINES}\t\t\t\t2099-01-01\n")
        self.assertEqual((out["newer"], self.kinds(self.st)[LUMINES]), (1, "elsewhere"))
        self.assertEqual([r["kind"] for r in self.st.all(
            "SELECT kind FROM corrections WHERE subject = ? AND source = 'yours'", (LUMINES,))], ["not_on"])

    def test_not_a_file_of_corrections(self):
        for text, said in (("hello\tworld\n", "isn't a file of corrections"),
                           ("# Liner Notes corrections, format 9: ...\n", "newer Liner Notes")):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, said):
                corrections.import_text(self.st, text)
        with self.assertRaisesRegex(ValueError, "too large"):
            corrections.import_text(self.st, corrections.LIST_HEADER + "\n" + "#" * corrections.IMPORT_MAX)
        # A byte order mark and Windows line ends read.
        out = corrections.import_text(self.st, "﻿" + corrections.LIST_HEADER + "\r\n"
                                      f"psp\tnot_on\t{PVZ}\t\t\t\t2026-02-01\r\n")
        self.assertEqual(out["new"], 1)


class MirrorTest(unittest.TestCase):
    """The mirror in the data folder: written after each change, and read into a database made anew."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], host="127.0.0.1", port=0)
        self.mirror = self.cfg.data / corrections.MIRROR

    def service(self):
        svc = Service(self.cfg)
        history.refresh_catalog(svc.store, PspWiki(dict(GAMES)), "psp", since=time.time() + 1)
        return svc

    def kinds(self, svc):
        return {r["qid"]: r["kind"] or "" for r in svc.store.all("SELECT qid, kind FROM catalog WHERE system = 'psp'")}

    def test_a_rebuilt_database_gets_them_back(self):
        svc = self.service()
        self.assertFalse(self.mirror.exists())  # nothing of yours, nothing written
        self.assertFalse(svc._refilled)
        svc.correct({"system": "psp", "kind": "not_on", "subject": PVZ})
        svc.correct({"system": "psp", "kind": "year", "subject": LUMINES, "value": "2005"})
        corrections.load_shared(svc.store, "psp", SHARED_PSP)
        svc.correct({"aside": svc.store.one("SELECT id FROM corrections WHERE source = 'shared'")["id"]})
        self.assertEqual(self.mirror.read_text(), svc.export_corrections())
        undone = svc.correct({"system": "psp", "kind": "name", "subject": DAXTER, "value": "Daxter X"})
        svc.correct({"undo": undone["correction"]["id"]})
        self.assertNotIn("Daxter X", self.mirror.read_text())
        before = self.kinds(svc), svc.export_corrections()
        self.assertEqual(svc.settings()["corrections"], 3)

        # The database is deleted to rebuild: a new start fills the table from the mirror, the
        # corrections wait for the catalogue and apply when it is read, and the set-aside holds
        # once the shared list is read again.
        for p in self.cfg.data.glob("liner-notes.sqlite*"):
            p.unlink()
        svc = Service(self.cfg)
        self.assertTrue(svc._refilled)
        self.assertEqual({r["state"] for r in svc.store.all("SELECT state FROM corrections")}, {"waiting", ""})
        self.assertIn("Brought back your corrections", svc.store.events()[0]["message"])
        history.refresh_catalog(svc.store, PspWiki(dict(GAMES)), "psp")
        corrections.load_shared(svc.store, "psp", SHARED_PSP)
        self.assertEqual((self.kinds(svc), svc.export_corrections()), before)
        self.assertEqual(svc.store.one("SELECT year FROM catalog WHERE qid = ?", (LUMINES,))["year"], 2005)

        # A start with corrections of yours leaves the mirror as it is, and one with none and no
        # mirror reads nothing.
        svc = Service(self.cfg)
        self.assertFalse(svc._refilled)
        self.assertEqual(svc.export_corrections(), before[1])

    def test_the_first_start_writes_it(self):
        svc = self.service()
        corrections.save(svc.store, "psp", "not_on", PVZ)  # as an older version saved it: no mirror
        self.assertFalse(self.mirror.exists())
        Service(self.cfg)
        self.assertIn(f"psp\tnot_on\t{PVZ}", self.mirror.read_text())

    def test_import_writes_it_and_logs(self):
        svc = self.service()
        text = corrections.LIST_HEADER + f"\npsp\tnot_on\t{PVZ}\t\t\t\t2026-02-01\n"
        self.assertEqual(svc.import_corrections({"text": text, "preview": True})["new"], 1)
        self.assertFalse(self.mirror.exists())
        self.assertEqual(svc.import_corrections({"text": text})["new"], 1)
        self.assertIn(PVZ, self.mirror.read_text())
        self.assertEqual(self.kinds(svc)[PVZ], "elsewhere")
        self.assertTrue(svc.store.events()[0]["message"].startswith("Imported a file of corrections: 1 correction: 1 new."))
        with self.assertRaisesRegex(ValueError, "Pick a file"):
            svc.import_corrections({"text": ""})


class MigrationTest(unittest.TestCase):
    def test_an_install_from_before_gains_the_table_and_the_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "liner-notes.db"
            old = SCHEMA
            start = old.index("CREATE TABLE IF NOT EXISTS catalog (")
            line = old.index("    fixed ", start)
            old = old[:line] + old[old.index("\n", line) + 1:]
            start = old.index("-- What someone said")
            old = old[:start] + old[old.index("CREATE TABLE IF NOT EXISTS settings", start):]
            db = sqlite3.connect(path)
            db.executescript(old + "INSERT INTO catalog(system, qid, label) VALUES('psp', 'Q1000', 'Plants vs. Zombies');")
            self.assertNotIn("fixed", {r[1] for r in db.execute("PRAGMA table_info(catalog)")})
            db.close()
            st = Store(path)
            self.assertEqual(st.one("SELECT fixed FROM catalog")["fixed"], "{}")
            corrections.save(st, "psp", "not_on", PVZ)
            self.assertEqual(st.one("SELECT kind FROM catalog")["kind"], "elsewhere")


class ServerTest(unittest.TestCase):
    """POST /api/corrections saves and takes back, and the game leaves what is offered at once."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")],
                                  host="127.0.0.1", port=0))
        library.save(self.svc.store, "lib", root / "lib")
        server.Handler.service = self.svc
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}")

    def test_save_and_undo(self):
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, year) "
               "VALUES('gb', 'Q301', 'Lantern Moth', '[\"Lantern Moth\"]', 1991)")
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 1)", (time.time(),))
        names.link(st, "gb")
        self.assertEqual(self.svc.missing("gb")["total"], 1)
        self.assertEqual([g["qid"] for g in self.svc.known("lantern")["games"]], ["Q301"])
        status, out = self.post("/api/corrections", {"system": "gb", "kind": "not_on", "subject": "Q301",
                                                     "evidence": "https://example.org/"})
        self.assertEqual(status, 200)
        self.assertEqual((out["correction"]["kind"], out["correction"]["evidence"]), ("not_on", "https://example.org/"))
        self.assertEqual(self.svc.missing("gb")["total"], 0)
        self.assertEqual(self.svc.known("lantern")["games"], [])
        with self.assertRaisesRegex(ValueError, "never came out on the Game Boy"):
            self.svc.want({"system": "gb", "qid": "Q301", "title": "Lantern Moth"})
        self.assertEqual(self.post("/api/corrections", {"system": "gb", "kind": "year", "subject": "Q301",
                                                        "value": "soon"})[0], 400)
        self.assertEqual(self.post("/api/corrections", {"undo": 999})[0], 404)
        self.assertEqual(self.post("/api/corrections", {"undo": out["correction"]["id"]})[0], 200)
        self.assertEqual(self.svc.missing("gb")["total"], 1)
        self.assertEqual([e["kind"] for e in st.events()[:2]], ["corrections", "corrections"])

    def test_the_pages_say_what_was_corrected(self):
        """Something wrong? reads what the game's pages carry: the item page takes a corrected name
        over the item's own and says what the source had; a library game matched to it carries the
        same corrections; a game the catalogue doesn't list has nothing to correct."""
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, year) "
               "VALUES('gb', 'Q301', 'Lantern Moth', '[\"Lantern Moth\"]', 1991)")
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 1)", (time.time(),))
        st.run("INSERT INTO items(qid, label, fetched_at) VALUES('Q301', 'Lantern Moth', 0)")
        page = self.svc.item("gb", "Q301")
        self.assertEqual((page["name"], page["corrected"]["fixed"], page["corrected"]["list"]), ("Lantern Moth", {}, []))
        self.post("/api/corrections", {"system": "gb", "kind": "name", "subject": "Q301", "value": "Lantern Moth DX"})
        self.post("/api/corrections", {"system": "gb", "kind": "year", "subject": "Q301", "value": "1993"})
        page = self.svc.item("gb", "Q301")
        self.assertEqual((page["name"], page["year"]), ("Lantern Moth DX", 1993))
        c = page["corrected"]
        self.assertEqual((c["label"], c["year"], c["kind"]), ("Lantern Moth DX", 1993, ""))
        self.assertEqual((c["fixed"]["label"], c["fixed"]["year"]), ("Lantern Moth", 1991))
        self.assertEqual([(x["source"], x["kind"], x["says"], x["state"]) for x in c["list"]],
                         [("yours", "name", 'is called "Lantern Moth DX"', ""),
                          ("yours", "year", "came out on the Game Boy in 1993", "")])
        key = "lib/gb/Comet Garden (World).gb"
        st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q301', 'title', 0)", (key,))
        self.assertEqual([x["kind"] for x in self.svc.game(key)["corrected"]["list"]], ["name", "year"])
        st.run("UPDATE matches SET qid = 'Q999' WHERE key = ?", (key,))
        self.assertIsNone(self.svc.game(key)["corrected"])
        self.post("/api/corrections", {"undo": c["list"][0]["id"]})
        self.assertEqual(self.svc.item("gb", "Q301")["name"], "Lantern Moth")

    def test_export_and_import(self):
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, year) "
               "VALUES('gb', 'Q301', 'Lantern Moth', '[\"Lantern Moth\"]', 1991)")
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 1)", (time.time(),))
        self.post("/api/corrections", {"system": "gb", "kind": "year", "subject": "Q301", "value": "1993"})
        with urllib.request.urlopen(f"{self.base}/api/corrections/export") as r:
            self.assertEqual(r.headers["Content-Type"], "text/tab-separated-values; charset=utf-8")
            self.assertIn('filename="liner-notes-corrections.tsv"', r.headers["Content-Disposition"])
            text = r.read().decode()
        self.assertIn("gb\tyear\tQ301\t1993\t", text)
        st.run("DELETE FROM corrections")
        # Larger than MAX_BODY: the route takes a big body.
        big = text + "# " + "x" * server.MAX_BODY + "\n"
        status, out = self.post("/api/corrections/import", {"text": big, "preview": True})
        self.assertEqual((status, out["said"]), (200, "1 correction: 1 new."))
        self.assertIsNone(st.one("SELECT 1 AS x FROM corrections"))
        status, out = self.post("/api/corrections/import", {"text": big})
        self.assertEqual((status, out["new"]), (200, 1))
        self.assertEqual(st.one("SELECT year FROM catalog WHERE qid = 'Q301'")["year"], 1993)
        self.assertEqual(self.post("/api/corrections/import", {"text": "nope"})[0], 400)

    def test_share_is_a_draft_for_your_own_browser(self):
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, year) "
               "VALUES('gb', 'Q301', 'Lantern Moth', '[\"Lantern Moth\"]', 1991)")
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 1)", (time.time(),))
        _, out = self.post("/api/corrections", {"system": "gb", "kind": "not_on", "subject": "Q301"})
        with urllib.request.urlopen(f"{self.base}/api/corrections/share?id={out['correction']['id']}") as r:
            d = json.loads(r.read())
        self.assertEqual(unlink(d["wikidata"]["url"]), "-Q301\tP400\tQ186437")
        self.assertIsNone(d["report"])
        for bad, code in (("999", 404), ("x", 400)):
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(f"{self.base}/api/corrections/share?id={bad}")
            e.exception.close()
            self.assertEqual(e.exception.code, code)
        self.assertEqual(st.one("SELECT COUNT(*) AS n FROM corrections")["n"], 1)  # drafting saves nothing

    def test_how_do_you_know_is_filled_from_your_copy(self):
        """Your copy's header and hashes, never its file's name or folder."""
        out = self.svc.cartridge("lib/gb/Comet Garden (World).gb")
        self.assertIn("evidence", out)
        self.assertNotIn("Comet Garden (World)", out["evidence"])
        self.assertIn("SHA-1 " + out["sha1"], out["evidence"])
        said = corrections.evidence({
            "file": "Lantern Moth (Japan).gb", "size": 32768, "crc32": "1a2b3c4d", "sha1": "f" * 40,
            "dump": {"name": "Lantern Moth (Japan)", "source": "no-intro"},
            "facts": [["Internal title", "LANTERNMOTH"], ["Mirroring", "Vertical"], ["Game code", "DMG-LM-JPN"]]})
        self.assertEqual(said, "My copy: No-Intro: Lantern Moth (Japan); Internal title: LANTERNMOTH; "
                               "Game code: DMG-LM-JPN; 32,768 bytes; CRC32 1a2b3c4d; SHA-1 " + "f" * 40 + ".")
        self.assertEqual(corrections.evidence({}), "")


if __name__ == "__main__":
    unittest.main()
