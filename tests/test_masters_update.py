"""Monthly masters update (pressbuild.update, pressing.load_text, docs/design/masters.md section 4):
new entries and one twelfth of the rest, byte-for-byte preservation of unchanged entries, partial
updates keeping other systems' shared rows, and withdrawn.tsv enforcement. Offline."""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (no downloads)
import test_dumps
import test_pressbuild
from linernotes import __main__ as cli
from linernotes import boxart, dumps, history, masters, names, pressbuild, pressing, studios
from linernotes.store import Store
from linernotes.wiki import client as wclient
from linernotes.wiki import wikidata, wikipedia

REPO = test_pressbuild.REPO
READ = 1_790_000_000.0
SHA = "a" * 40
TAKE = "0123456789abcdef"


def _pick_qids(target: int, want: int, match: bool) -> list[str]:
    out = []
    n = 1
    while len(out) < want:
        q = f"Q{n}"
        if (pressbuild.slice_of(q) == target) == match:
            out.append(q)
        n += 1
    return out


def _pick_titles(prefix: str, target: int, want: int, match: bool) -> list[str]:
    out = []
    n = 1
    while len(out) < want:
        t = f"{prefix} {n}"
        if (pressbuild.slice_of(t) == target) == match:
            out.append(t)
        n += 1
    return out


class DynamicWiki(test_pressbuild.Wiki):
    """Fake Wikimedia serving configurable catalog items, studio facts, edits and revisions."""

    def __init__(self, games: dict[str, list[tuple[str, str, int, str | None]]],
                 item_facts: dict[str, dict] | None = None,
                 studio_labels: dict[str, str] | None = None):
        super().__init__()
        self.games = games
        self.item_facts = item_facts or {}
        self.studio_labels = studio_labels or {}
        self.labels = {q: label for rows in games.values() for q, label, _y, _t in rows}
        self.enwikis = {q: title for rows in games.values() for q, _label, _y, title in rows}
        self.rev_map: dict[str, int] = {}

    def catalog(self, client, platforms):
        self.ask("catalog", platforms)
        rows = self.games.get(platforms[0], [])
        return [{"qid": q, "names": [label], "year": year, "enwiki": title, "links": 3}
                for q, label, year, title in rows]

    def describe(self, client, qids, known=frozenset()):
        self.ask("describe", list(qids))
        items = {}
        labels = {}
        for q in qids:
            facts = self.item_facts.get(q, {})
            items[q] = {
                "label": self.labels.get(q, q),
                "description": "",
                "enwiki": self.enwikis.get(q),
                "facts": facts,
                "identifiers": {},
            }
            for vals in facts.values():
                for v in vals:
                    ref = v.get("id")
                    if ref and ref not in known:
                        labels[ref] = {"label": self.studio_labels.get(ref, ref), "enwiki": None}
        return items, labels

    def entities(self, client, ids, props="labels|descriptions|claims|sitelinks"):
        self.ask("entities", list(ids))
        out = {}
        for q in ids:
            if q in self.studio_labels:
                out[q] = {"id": q, "labels": {"en": {"value": self.studio_labels[q]}}, "claims": {}, "sitelinks": {}}
        return out

    def revisions(self, client, titles):
        self.ask("revisions", list(titles))
        return {t: self.rev_map.get(t, self.revs.get(t, 1)) for t in titles}

    def fetch(self, client, title, with_infobox=False):
        self.ask("article", title)
        rev = self.rev_map.get(title, self.revs.get(title, 1))
        doc = wikipedia.reduce(f"<html><body><section><p>{title} rev {rev}.</p></section></body></html>")
        doc["revid"] = rev
        return doc

    def machine(self, store, client, sid):
        self.ask("machine", sid)
        title = f"Machine {sid}"
        doc = wikipedia.reduce(f"<html><body><section><p>{title} hardware.</p></section></body></html>")
        doc["revid"] = 1
        history.save_article(store, title, doc)
        store.run("INSERT OR REPLACE INTO machines(system, qid, enwiki, facts, infobox, fetched_at) "
                  "VALUES(?, ?, ?, ?, '[]', ?)",
                  (sid, f"Q99{pressbuild.slice_of(sid)}", title,
                   json.dumps({"reader": 2}), time.time()))

    @contextlib.contextmanager
    def on(self):
        with super().on(), mock.patch.object(wikidata, "entities", self.entities):
            yield


class MastersUpdateTest(unittest.TestCase):
    FOLDERS = {
        pressbuild.RDB_LISTING: {"Nintendo - Game Boy.rdb": "r1"},
        pressbuild.RETOOL_LISTING: {"Nintendo - Game Boy (No-Intro).json": "t1"},
    }

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.masters = self.root / "masters"
        for d in ("data", "frames", "verdicts"):
            (self.masters / d).mkdir(parents=True)
        (self.masters / "withdrawn.tsv").write_text("# kind, system, key, day, ref, why\n", encoding="utf-8")

    def seed_masters(self, wiki: DynamicWiki, system_ids: list[str], github=None, read_at: float | None = None,
                     extra_state: dict | None = None) -> dict:
        """Build a masters tree using the same readers and export it as text."""
        github = github or test_pressbuild.GitHub(self.FOLDERS)
        now = time.time() if read_at is None else read_at
        work = self.root / "seed-work"
        out = self.root / "seed-out"
        with mock.patch("time.time", return_value=now), wiki.on():
            report = pressbuild.build(out, system_ids, wiki, github, boxart.Gate(),
                                      work=work, tag="2026-12", withdrawn=[])
        self.assertEqual(report["errors"], [])
        store = Store(work / "build.db")
        try:
            state = pressing.export(store, self.masters, system_ids, text=True,
                                    sources=report["index"]["sources"],
                                    retool_licence="BSD 3-Clause License")
        finally:
            if store._memory is not None:
                store._memory.close()
        if extra_state:
            s = json.loads((self.masters / "data" / "state.json").read_text(encoding="utf-8"))
            s.setdefault("files", {}).update(extra_state.get("files", {}))
            s.setdefault("sources", {}).update(extra_state.get("sources", {}))
            (self.masters / "data" / "state.json").write_text(
                json.dumps(s, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        return state

    def rows(self, name: str) -> list[dict]:
        p = self.masters / "data" / name
        return [r for r, _line in pressing.text_rows(p)]

    def test_slice_of_is_stable_and_spreads_across_twelve_slices(self):
        self.assertEqual(pressbuild.slice_of("Q42"), pressbuild.slice_of("Q42"))
        seen = {pressbuild.slice_of(f"Q{n}") for n in range(1, 500)}
        self.assertEqual(seen, set(range(pressbuild.SLICES)))
        for s in seen:
            self.assertTrue(0 <= s < 12)

    def test_update_reads_new_entries_and_only_this_slice_of_existing(self):
        gb_slice = pressbuild.slice_of("gb")
        other_slice = (gb_slice + 1) % 12
        in_items = _pick_qids(gb_slice, 2, True)
        out_items = _pick_qids(gb_slice, 2, False)
        in_titles = _pick_titles("Slice Game", gb_slice, 2, True)
        out_titles = _pick_titles("Other Game", gb_slice, 2, False)
        in_studio = _pick_qids(gb_slice, 1, True)
        while in_studio[0] in in_items:
            in_studio = [f"Q{int(in_studio[0][1:]) + 100}"]
            if pressbuild.slice_of(in_studio[0]) != gb_slice:
                in_studio = _pick_qids(gb_slice, 5, True)[-1:]
        out_studio = _pick_qids(gb_slice, 5, False)[-1:]
        # Ensure studio qids are disjoint from game qids.
        used = set(in_items + out_items)
        s_in = next(f"Q{n}" for n in range(500, 1000) if f"Q{n}" not in used and pressbuild.slice_of(f"Q{n}") == gb_slice)
        s_out = next(f"Q{n}" for n in range(500, 1000) if f"Q{n}" not in used and pressbuild.slice_of(f"Q{n}") != gb_slice)
        new_q = next(f"Q{n}" for n in range(1000, 1200) if pressbuild.slice_of(f"Q{n}") == other_slice)
        new_title = _pick_titles("Brand New", gb_slice, 1, False)[0]

        gb_plat = pressbuild.systems.get("gb").platforms[0]
        base_games = [
            (in_items[0], in_titles[0], 1992, in_titles[0]),
            (in_items[1], in_titles[1], 1992, in_titles[1]),
            (out_items[0], out_titles[0], 1992, out_titles[0]),
            (out_items[1], out_titles[1], 1992, out_titles[1]),
        ]
        # Each studio develops >= 2 games so it qualifies for studios.MIN_READ.
        facts = {
            in_items[0]: {"P178": [{"id": s_in}, {"id": s_out}]},
            in_items[1]: {"P178": [{"id": s_in}, {"id": s_out}]},
        }
        studio_labels = {s_in: "In Slice Studio", s_out: "Out Slice Studio"}
        seed_wiki = DynamicWiki({gb_plat: base_games}, facts, studio_labels)
        t0 = time.time() - 60  # fresh enough that needs/gems are not stale
        self.seed_masters(
            seed_wiki, ["gb"], read_at=t0,
            extra_state={"files": {"c64.tosec.jsonl": {"read_at": {"tosec": t0}}},
                         "sources": {"tosec": {"release": "2025-03-13", "url": "https://www.tosecdev.org"}}},
        )
        (self.masters / "data" / "c64.tosec.jsonl").write_text(
            '{"pressing":1,"system":"c64","part":"tosec"}\n', encoding="utf-8")

        before_items = {r["qid"]: r for r in self.rows("gb.jsonl") if r["t"] == "items"}
        before_arts = {r["title"]: r for r in self.rows("gb.articles.jsonl") if r["t"] == "articles"}
        before_studios = {r["qid"]: r for r in self.rows("shared.jsonl") if r["t"] == "studios"}
        self.assertIn(s_in, before_studios)
        self.assertIn(s_out, before_studios)

        # Now run update for gb_slice:
        # - in_items[0] and out_items[0] are edited remotely (only in_items[0] should be fetched)
        # - in_titles[0] and out_titles[0] moved revid (only in_titles[0] should be fetched)
        # - s_in and s_out edited remotely (only s_in should be fetched)
        # - new_q/new_title added to catalog even though it is NOT in gb_slice
        upd_wiki = DynamicWiki({gb_plat: [*base_games, (new_q, new_title, 1993, new_title)]}, facts, studio_labels)
        upd_wiki.edits = {in_items[0]: t0 + 10, out_items[0]: t0 + 10, s_in: t0 + 10, s_out: t0 + 10}
        upd_wiki.rev_map = {in_titles[0]: 2, out_titles[0]: 2}
        gh = test_pressbuild.GitHub(self.FOLDERS)
        with upd_wiki.on():
            report = pressbuild.update(self.masters, ["gb"], upd_wiki, gh, boxart.Gate(), slice_=gb_slice)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["slice"], gb_slice)

        edited_asked = [q for batch in upd_wiki.asked.get("edited", []) for q in batch]
        described = [q for batch in upd_wiki.asked.get("describe", []) for q in batch]
        rev_checked = [t for batch in upd_wiki.asked.get("revisions", []) for t in batch]
        fetched = upd_wiki.asked.get("article", [])

        # Items: only slice items checked; new + moved slice item fetched.
        self.assertIn(in_items[0], edited_asked)
        self.assertIn(in_items[1], edited_asked)
        self.assertNotIn(out_items[0], edited_asked)
        self.assertNotIn(out_items[1], edited_asked)
        self.assertEqual(sorted(described), sorted([new_q, in_items[0]]))

        # Studios: only s_in checked and re-read; s_out untouched.
        self.assertIn(s_in, edited_asked)
        self.assertNotIn(s_out, edited_asked)
        entities_asked = [q for batch in upd_wiki.asked.get("entities", []) for q in batch]
        self.assertIn(s_in, entities_asked)
        self.assertNotIn(s_out, entities_asked)

        # Articles: only slice titles checked; new + moved slice title fetched.
        self.assertIn(in_titles[0], rev_checked)
        self.assertIn(in_titles[1], rev_checked)
        self.assertNotIn(out_titles[0], rev_checked)
        self.assertNotIn(out_titles[1], rev_checked)
        self.assertIn(new_title, fetched)
        self.assertIn(in_titles[0], fetched)
        self.assertNotIn(in_titles[1], fetched)
        self.assertNotIn(out_titles[0], fetched)
        self.assertNotIn(out_titles[1], fetched)

        # Unchanged entries keep exact original rows and timestamps.
        after_items = {r["qid"]: r for r in self.rows("gb.jsonl") if r["t"] == "items"}
        after_arts = {r["title"]: r for r in self.rows("gb.articles.jsonl") if r["t"] == "articles"}
        after_studios = {r["qid"]: r for r in self.rows("shared.jsonl") if r["t"] == "studios"}
        self.assertEqual(after_items[in_items[1]], before_items[in_items[1]])
        self.assertEqual(after_items[out_items[0]], before_items[out_items[0]])
        self.assertGreater(after_items[in_items[0]]["fetched_at"], before_items[in_items[0]]["fetched_at"])
        self.assertIn(new_q, after_items)

        self.assertEqual(after_arts[in_titles[1]], before_arts[in_titles[1]])
        self.assertEqual(after_arts[out_titles[0]], before_arts[out_titles[0]])
        self.assertEqual(after_arts[in_titles[0]]["revid"], 2)
        self.assertIn(new_title, after_arts)

        self.assertEqual(after_studios[s_out], before_studios[s_out])
        self.assertGreater(after_studios[s_in]["fetched_at"], before_studios[s_in]["fetched_at"])

        # state.json keeps existing TOSEC entry/source; partial update does NOT stamp the slice (R6).
        state = json.loads((self.masters / "data" / "state.json").read_text(encoding="utf-8"))
        self.assertFalse(report["slice_stamped"])
        self.assertNotIn(str(gb_slice), state.get("slices") or {})
        self.assertEqual(state["sources"]["tosec"]["release"], "2025-03-13")
        self.assertIn("c64.tosec.jsonl", state["files"])

        # A full run (every_system == ["gb"]) DOES stamp the slice.
        upd_wiki_full = DynamicWiki({gb_plat: [*base_games, (new_q, new_title, 1993, new_title)]}, facts, studio_labels)
        with upd_wiki_full.on(), mock.patch.object(pressbuild, "every_system", return_value=["gb"]):
            rep_full = pressbuild.update(self.masters, ["gb"], upd_wiki_full,
                                         test_pressbuild.GitHub(self.FOLDERS), boxart.Gate(), slice_=gb_slice)
        self.assertEqual(rep_full["errors"], [])
        self.assertTrue(rep_full["slice_stamped"])
        state = json.loads((self.masters / "data" / "state.json").read_text(encoding="utf-8"))
        self.assertIn(str(gb_slice), state["slices"])

        # Machine gb is in gb_slice so its check ran; running other_slice must NOT check gb's machine.
        upd_wiki2 = DynamicWiki({gb_plat: [*base_games, (new_q, new_title, 1993, new_title)]}, facts, studio_labels)
        with upd_wiki2.on():
            rep2 = pressbuild.update(self.masters, ["gb"], upd_wiki2, test_pressbuild.GitHub(self.FOLDERS),
                                     boxart.Gate(), slice_=other_slice)
        self.assertEqual(rep2["errors"], [])
        self.assertEqual(rep2["machines"]["checked"], 0)
        self.assertNotIn("machine", upd_wiki2.asked)
        self.assertEqual(masters.check(self.masters)[0], [])

    def test_unmoved_sources_skip_downloads_and_partial_update_keeps_other_systems_shared(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        pdp1_plat = pressbuild.systems.get("pdp1").platforms[0]
        wiki = DynamicWiki({
            gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")],
            pdp1_plat: [("Q20", "Spacewar!", 1962, "Spacewar!")],
        })
        t0 = time.time() - 60
        self.seed_masters(wiki, ["gb", "pdp1"], read_at=t0)
        before_gb = (self.masters / "data" / "gb.jsonl").read_bytes()
        before_gb_art = (self.masters / "data" / "gb.articles.jsonl").read_bytes()
        before_shared_machines = {r["system"] for r in self.rows("shared.jsonl") if r["t"] == "machines"}
        before_shared_arts = {r["title"] for r in self.rows("shared.jsonl") if r["t"] == "articles"}
        self.assertEqual(before_shared_machines, {"gb", "pdp1"})
        self.assertIn("Machine pdp1", before_shared_arts)

        # Pick a slice that matches neither Q1 nor "Lantern Moth" nor "gb" nor "1992 in video games".
        avoid = {pressbuild.slice_of(k) for k in ("Q1", "Lantern Moth", "gb", "1992 in video games")}
        quiet_slice = next(s for s in range(12) if s not in avoid)

        gh = test_pressbuild.GitHub(self.FOLDERS)
        upd_wiki = DynamicWiki({
            gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")],
            pdp1_plat: [("Q20", "Spacewar!", 1962, "Spacewar!")],
        })
        with upd_wiki.on():
            report = pressbuild.update(self.masters, ["gb"], upd_wiki, gh, boxart.Gate(), slice_=quiet_slice)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["systems"]["gb"]["names"], "unmoved")
        rdb_url = names.RDB.format(name=urllib.parse.quote("Nintendo - Game Boy"))
        self.assertNotIn(rdb_url, gh.urls)
        self.assertNotIn(test_dumps.DAT_URL, gh.urls)
        self.assertEqual((self.masters / "data" / "gb.jsonl").read_bytes(), before_gb)
        self.assertEqual((self.masters / "data" / "gb.articles.jsonl").read_bytes(), before_gb_art)
        after_shared_machines = {r["system"] for r in self.rows("shared.jsonl") if r["t"] == "machines"}
        self.assertEqual(after_shared_machines, {"gb", "pdp1"})
        after_shared_arts = {r["title"] for r in self.rows("shared.jsonl") if r["t"] == "articles"}
        self.assertIn("Machine pdp1", after_shared_arts)
        self.assertEqual(masters.check(self.masters)[0], [])

    def test_withdrawn_rows_are_refused_and_removed(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        games = [
            ("Q1", "Lantern Moth", 1992, "Lantern Moth"),
            ("Q2", "The Hollow Family", 1993, "The Hollow Family"),
            ("Q3", "Snow Ward", 1990, "Snow Ward"),
        ]
        seed_wiki = DynamicWiki({gb_plat: games})
        t0 = time.time() - 60
        self.seed_masters(seed_wiki, ["gb"], read_at=t0)

        # Add withdrawn entries covering every row kind (plus a valid frame line).
        (self.masters / "withdrawn.tsv").write_text(
            "# kind, system, key, day, ref, why\n"
            "article\t\tLantern Moth\t2026-12-20\t#3\tpublisher notice\n"
            "article\t\tShadow Moth\t2026-12-20\t#4\tnew game takedown\n"
            "item\tgb\tQ2\t2026-12-20\t#5\titem takedown\n"
            "item\t\tQ99\t2026-12-20\t#6\tnew item takedown\n"
            f"dump\tgb\t{test_dumps.sha(1)}\t2026-12-20\t#7\tdump takedown\n"
            f"picture\t\t{REPO}/Hotaru Ga (Japan).png\t2026-12-20\t#8\tpic takedown\n"
            f"frame\tgb\t{SHA}/{TAKE}\t2026-12-20\t#9\tframe takedown\n",
            encoding="utf-8",
        )
        upd_wiki = DynamicWiki({gb_plat: [*games, ("Q4", "Shadow Moth", 1994, "Shadow Moth"),
                                          ("Q99", "Banned Game", 1995, "Banned Game")]})
        gh = test_pressbuild.GitHub(self.FOLDERS)
        with upd_wiki.on():
            report = pressbuild.update(self.masters, ["gb"], upd_wiki, gh, boxart.Gate(),
                                       slice_=pressbuild.slice_of("Lantern Moth"))
        self.assertEqual(report["errors"], [])
        self.assertGreater(report["withdrawn"], 0)
        fetched = upd_wiki.asked.get("article", [])
        rev_checked = [t for batch in upd_wiki.asked.get("revisions", []) for t in batch]
        described = [q for batch in upd_wiki.asked.get("describe", []) for q in batch]
        self.assertNotIn("Lantern Moth", fetched)
        self.assertNotIn("Shadow Moth", fetched)
        self.assertNotIn("Banned Game", fetched)
        self.assertNotIn("Lantern Moth", rev_checked)
        self.assertNotIn("Q2", described)
        self.assertNotIn("Q99", described)

        gb_rows = self.rows("gb.jsonl")
        art_titles = {r["title"] for r in self.rows("gb.articles.jsonl") if r["t"] == "articles"}
        gem_titles = {r["title"] for r in self.rows("shared.jsonl") if r["t"] == "gems"}
        self.assertNotIn("Lantern Moth", art_titles)
        self.assertNotIn("Shadow Moth", art_titles)
        self.assertNotIn("Lantern Moth", gem_titles)
        self.assertFalse(any(r["t"] == "catalog" and r["qid"] in ("Q2", "Q99") for r in gb_rows))
        self.assertFalse(any(r["t"] == "items" and r["qid"] in ("Q2", "Q99") for r in gb_rows))
        self.assertFalse(any(r["t"] == "dumps" and r["sha1"] == test_dumps.sha(1) for r in gb_rows))
        self.assertFalse(any(r["t"] == "art_names" and r["name"] == "Hotaru Ga (Japan).png" for r in gb_rows))
        self.assertEqual(masters.check(self.masters)[0], [])

        # Missing why column stops update before modifying data/.
        before = (self.masters / "data" / "gb.jsonl").read_bytes()
        (self.masters / "withdrawn.tsv").write_text("article\t\tSnow Ward\t2026-12-20\t#10\n", encoding="utf-8")
        with upd_wiki.on(), self.assertRaises(ValueError):
            pressbuild.update(self.masters, ["gb"], upd_wiki, gh, boxart.Gate(), slice_=0)
        self.assertEqual((self.masters / "data" / "gb.jsonl").read_bytes(), before)

        # A withdrawn article's gem row is caught by check-masters too.
        (self.masters / "withdrawn.tsv").write_text(
            "# kind, system, key, day, ref, why\n"
            "article\t\tSnow Ward\t2026-12-20\t#11\tgem takedown\n", encoding="utf-8")
        shared_path = self.masters / "data" / "shared.jsonl"
        shared_rows = [r for r, _ in pressing.text_rows(shared_path)]
        w = pressing.TextWriter(self.masters / "data", None, "shared")
        for r in shared_rows:
            t = r.pop("t")
            w.row(t, r)
        w.row("gems", {"title": "Snow Ward", "snippet": "cult hit", "fetched": t0, "why": None, "why_rev": None})
        w.close()
        self.assertTrue(any("the article 'Snow Ward' is withdrawn" in p for p in masters.check(self.masters)[0]))

    def test_empty_or_shrinking_catalogue_keeps_existing_rows(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        games = [(f"Q{n}", f"Game {n}", 1992, f"Game {n}") for n in range(1, 13)]
        self.seed_masters(DynamicWiki({gb_plat: games}), ["gb"], read_at=time.time() - 60)
        before_gb = (self.masters / "data" / "gb.jsonl").read_bytes()
        before_arts = (self.masters / "data" / "gb.articles.jsonl").read_bytes()
        for returned in ([], games[:8]):
            upd_wiki = DynamicWiki({gb_plat: returned})
            with upd_wiki.on():
                report = pressbuild.update(self.masters, ["gb"], upd_wiki, test_pressbuild.GitHub(self.FOLDERS),
                                           boxart.Gate(), slice_=0)
            self.assertTrue(any("catalogue shrank" in e for e in report["errors"]))
            self.assertEqual((self.masters / "data" / "gb.jsonl").read_bytes(), before_gb)
            self.assertEqual((self.masters / "data" / "gb.articles.jsonl").read_bytes(), before_arts)
            self.assertEqual(masters.check(self.masters)[0], [])

    def test_failed_names_reread_after_reading_bump_keeps_existing_rows(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        self.seed_masters(DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]}),
                          ["gb"], read_at=time.time() - 60)
        before_dumps = [r for r in self.rows("gb.jsonl") if r["t"] == "dumps"]
        before_names = [r for r in self.rows("gb.jsonl") if r["t"] == "known_names"]
        self.assertTrue(before_dumps and before_names)
        upd_wiki = DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]})
        with upd_wiki.on(), \
                mock.patch.object(dumps, "READING", dumps.READING + 1), \
                mock.patch.object(names, "READING", names.READING + 1), \
                mock.patch.object(names, "refresh", side_effect=RuntimeError("boom")):
            report = pressbuild.update(self.masters, ["gb"], upd_wiki, test_pressbuild.GitHub(self.FOLDERS),
                                       boxart.Gate(), slice_=0)
        self.assertTrue(any(e.startswith("gb names:") for e in report["errors"]))
        self.assertEqual([r for r in self.rows("gb.jsonl") if r["t"] == "dumps"], before_dumps)
        self.assertEqual([r for r in self.rows("gb.jsonl") if r["t"] == "known_names"], before_names)
        self.assertEqual(masters.check(self.masters)[0], [])
        state = json.loads((self.masters / "data" / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("gb", (state["sources"].get("libretro-database") or {}).get("blobs") or {})
        # A second, healthy run under the same bumped reading must re-read, not report "unmoved".
        gh2 = test_pressbuild.GitHub(self.FOLDERS)
        with upd_wiki.on(), \
                mock.patch.object(dumps, "READING", dumps.READING + 1), \
                mock.patch.object(names, "READING", names.READING + 1):
            rep2 = pressbuild.update(self.masters, ["gb"], upd_wiki, gh2, boxart.Gate(), slice_=0)
        self.assertEqual(rep2["errors"], [])
        self.assertNotEqual(rep2["systems"]["gb"]["names"], "unmoved")
        rdb_url = names.RDB.format(name=urllib.parse.quote("Nintendo - Game Boy"))
        self.assertIn(rdb_url, gh2.urls)

    def test_silent_dumps_failure_reports_error_and_drops_blob(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        self.seed_masters(DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]}),
                          ["gb"], read_at=time.time() - 60)
        before_dumps = [r for r in self.rows("gb.jsonl") if r["t"] == "dumps"]
        moved_folders = {
            pressbuild.RDB_LISTING: {"Nintendo - Game Boy.rdb": "r2"},
            pressbuild.RETOOL_LISTING: {"Nintendo - Game Boy (No-Intro).json": "t1"},
        }
        upd_wiki = DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]})
        with upd_wiki.on(), mock.patch.object(dumps, "read", side_effect=RuntimeError("dat 500")):
            report = pressbuild.update(self.masters, ["gb"], upd_wiki, test_pressbuild.GitHub(moved_folders),
                                       boxart.Gate(), slice_=0)
        self.assertTrue(any("gb dumps: not read" in e for e in report["errors"]))
        state = json.loads((self.masters / "data" / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("gb", (state["sources"].get("libretro-database") or {}).get("blobs") or {})
        self.assertEqual([r for r in self.rows("gb.jsonl") if r["t"] == "dumps"], before_dumps)

    def test_studio_label_batch_failure_is_caught_and_retried(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        s_in = next(f"Q{n}" for n in range(500, 600) if pressbuild.slice_of(f"Q{n}") == 0)
        games = [("Q1", "Lantern Moth", 1992, "Lantern Moth"), ("Q2", "Snow Ward", 1993, "Snow Ward")]
        facts = {"Q1": {"P178": [{"id": s_in}]}, "Q2": {"P178": [{"id": s_in}]}}
        label_ref = "Q777"
        self.seed_masters(DynamicWiki({gb_plat: games}, facts, {s_in: "Studio", label_ref: "Japan"}),
                          ["gb"], read_at=time.time() - 60)

        def studio_ent(client, ids, props="labels|descriptions|claims|sitelinks"):
            if props == "labels|sitelinks":
                return {}
            return {
                q: {"id": q, "labels": {"en": {"value": "Studio"}},
                    "claims": {"P17": [{"rank": "normal", "mainsnak": {
                        "datavalue": {"type": "wikibase-entityid", "value": {"id": label_ref}}}}]},
                    "sitelinks": {}}
                for q in ids
            }

        # Remove label_ref from labels so studios.read must fetch it.
        shared_path = self.masters / "data" / "shared.jsonl"
        kept = [r for r, _ in pressing.text_rows(shared_path) if not (r["t"] == "labels" and r["qid"] == label_ref)]
        w = pressing.TextWriter(self.masters / "data", None, "shared")
        for r in kept:
            t = r.pop("t")
            w.row(t, r)
        w.close()

        # Fail once on label fetch, then succeed on recovery retry.
        calls = [0]

        def flaky_once(client, ids, props="labels|descriptions|claims|sitelinks"):
            if props == "labels|sitelinks":
                calls[0] += 1
                if calls[0] == 1:
                    raise wclient.WikiError("label 503")
                return {label_ref: {"id": label_ref, "labels": {"en": {"value": "Japan"}}, "sitelinks": {}}}
            return studio_ent(client, ids, props=props)

        upd_wiki = DynamicWiki({gb_plat: games}, facts, {s_in: "Studio", label_ref: "Japan"})
        upd_wiki.edits = {s_in: time.time()}
        with upd_wiki.on(), \
                mock.patch.object(wikidata, "entities", flaky_once), \
                mock.patch.object(pressbuild, "every_system", return_value=["gb"]):
            rep = pressbuild.update(self.masters, ["gb"], upd_wiki, test_pressbuild.GitHub(self.FOLDERS),
                                    boxart.Gate(), slice_=0)
        self.assertEqual(rep["errors"], [])
        self.assertTrue(rep["slice_stamped"])
        self.assertGreaterEqual(calls[0], 2)
        labels_now = {r["qid"]: r["label"] for r in self.rows("shared.jsonl") if r["t"] == "labels"}
        self.assertEqual(labels_now.get(label_ref), "Japan")

        # Persistent label failure is caught, reported in errors, and does not stamp the slice.
        kept = [r for r, _ in pressing.text_rows(shared_path) if not (r["t"] == "labels" and r["qid"] == label_ref)]
        w = pressing.TextWriter(self.masters / "data", None, "shared")
        for r in kept:
            t = r.pop("t")
            w.row(t, r)
        w.close()

        def always_fail(client, ids, props="labels|descriptions|claims|sitelinks"):
            if props == "labels|sitelinks":
                raise wclient.WikiError("label down")
            return studio_ent(client, ids, props=props)

        upd_wiki2 = DynamicWiki({gb_plat: games}, facts, {s_in: "Studio", label_ref: "Japan"})
        upd_wiki2.edits = {s_in: time.time()}
        with upd_wiki2.on(), \
                mock.patch.object(wikidata, "entities", always_fail), \
                mock.patch.object(pressbuild, "every_system", return_value=["gb"]):
            rep2 = pressbuild.update(self.masters, ["gb"], upd_wiki2, test_pressbuild.GitHub(self.FOLDERS),
                                     boxart.Gate(), slice_=0)
        self.assertFalse(rep2["slice_stamped"])
        self.assertTrue(any("studios labels:" in e for e in rep2["errors"]))

        # A third, healthy run repairs the missing label because the failed studio row was rolled back (T2).
        def healthy_ent(client, ids, props="labels|descriptions|claims|sitelinks"):
            if props == "labels|sitelinks":
                return {label_ref: {"id": label_ref, "labels": {"en": {"value": "Japan"}}, "sitelinks": {}}}
            return studio_ent(client, ids, props=props)

        with upd_wiki2.on(), \
                mock.patch.object(wikidata, "entities", healthy_ent), \
                mock.patch.object(pressbuild, "every_system", return_value=["gb"]):
            rep3 = pressbuild.update(self.masters, ["gb"], upd_wiki2, test_pressbuild.GitHub(self.FOLDERS),
                                     boxart.Gate(), slice_=0)
        self.assertEqual(rep3["errors"], [])
        self.assertTrue(rep3["slice_stamped"])
        labels_after = {r["qid"]: r["label"] for r in self.rows("shared.jsonl") if r["t"] == "labels"}
        self.assertEqual(labels_after.get(label_ref), "Japan")

    def test_hand_withdrawn_dump_leaving_orphan_title_loads_and_updates(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        self.seed_masters(DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]}),
                          ["gb"], read_at=time.time() - 60)
        gb_path = self.masters / "data" / "gb.jsonl"
        rows = [r for r, _ in pressing.text_rows(gb_path)]
        counts: dict[str, int] = {}
        for r in rows:
            if r["t"] == "dumps":
                counts[r["grp"]] = counts.get(r["grp"], 0) + 1
        target_grp = next(g for g in sorted(counts))
        removed_shas = [r["sha1"] for r in rows if r["t"] == "dumps" and r["grp"] == target_grp]
        w = pressing.TextWriter(self.masters / "data", "gb", "data")
        for r in rows:
            if r["t"] == "dumps" and r["grp"] == target_grp:
                continue
            t = r.pop("t")
            w.row(t, r)
        w.close()
        (self.masters / "withdrawn.tsv").write_text(
            "# kind, system, key, day, ref, why\n"
            + "".join(f"dump\tgb\t{s}\t2026-12-20\t#20\thand removal\n" for s in removed_shas),
            encoding="utf-8",
        )
        self.assertEqual(masters.check(self.masters)[0], [])
        upd_wiki = DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]})
        with upd_wiki.on():
            rep = pressbuild.update(self.masters, ["gb"], upd_wiki, test_pressbuild.GitHub(self.FOLDERS),
                                    boxart.Gate(), slice_=0)
        self.assertEqual(rep["errors"], [])
        self.assertFalse(any(r["t"] == "titles" and r["grp"] == target_grp for r in self.rows("gb.jsonl")))
        self.assertEqual(masters.check(self.masters)[0], [])

    def test_load_text_refuses_unreadable_rows(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        self.seed_masters(DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]}),
                          ["gb"], read_at=time.time() - 60)
        gb_path = self.masters / "data" / "gb.jsonl"
        gb_path.write_text(gb_path.read_text(encoding="utf-8") + '{"t":"catalog","qid":"bad"}\n', encoding="utf-8")
        store = Store(":memory:")
        self.addCleanup(store._memory.close)
        with self.assertRaises(ValueError):
            pressing.load_text(store, self.masters)

    def test_failed_slice_reads_retry_once_and_do_not_stamp_slice(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        target = pressbuild.slice_of("Lantern Moth")
        self.seed_masters(DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]}),
                          ["gb"], read_at=time.time() - 60)
        upd_wiki = DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]})
        upd_wiki.rev_map = {"Lantern Moth": 2}
        attempts = []

        def flaky_fetch(client, title, with_infobox=False):
            attempts.append(title)
            if title == "Lantern Moth":
                raise RuntimeError("transient 503")
            return DynamicWiki.fetch(upd_wiki, client, title, with_infobox=with_infobox)

        with upd_wiki.on(), mock.patch.object(wikipedia, "fetch", flaky_fetch):
            report = pressbuild.update(self.masters, ["gb"], upd_wiki, test_pressbuild.GitHub(self.FOLDERS),
                                       boxart.Gate(), slice_=target)
        self.assertEqual(attempts.count("Lantern Moth"), 2)
        self.assertEqual(report["articles"]["failed"], 1)
        self.assertFalse(report["slice_stamped"])
        self.assertTrue(any("articles: 1 failed after retry" in e for e in report["errors"]))
        state = json.loads((self.masters / "data" / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn(str(target), state.get("slices") or {})

    def test_cli_press_update(self):
        gb_plat = pressbuild.systems.get("gb").platforms[0]
        wiki = DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]})
        self.seed_masters(wiki, ["gb"], read_at=time.time() - 60)
        report_file = self.root / "report.json"
        out, err = io.StringIO(), io.StringIO()
        upd_wiki = DynamicWiki({gb_plat: [("Q1", "Lantern Moth", 1992, "Lantern Moth")]})
        with upd_wiki.on(), \
                mock.patch.object(pressbuild, "client", return_value=upd_wiki), \
                mock.patch.object(pressbuild, "GitHub", return_value=test_pressbuild.GitHub(self.FOLDERS)), \
                mock.patch.dict(os.environ, {"LINER_NOTES_DATA": str(self.root / "cfg")}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["press", "update", str(self.masters), "--systems", "gb", "--slice", "0",
                             "--contact", "https://github.com/Deep-Cuts", "--report", str(report_file)])
        self.assertEqual(code, 0, err.getvalue())
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["slice"], 0)
        self.assertEqual(json.loads(report_file.read_text(encoding="utf-8")), payload)


if __name__ == "__main__":
    unittest.main()
