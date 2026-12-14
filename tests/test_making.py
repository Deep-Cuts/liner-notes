import json
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import library, making
from linernotes.app import Service
from linernotes.config import Config, Library
from test_library import make_library

COMET = "lib/gb/Comet Garden (World).gb"
ORBIT = "lib/gb/Orbit, The (USA).gb"

SECTIONS = [
    {"title": "Gameplay", "level": 2, "html": "<p>You grow comets. It is calm.</p>"},
    {"title": "Development", "level": 2, "html": ""},
    {"title": "Music", "level": 3, "html": "<p>Koji Kondo wrote the music on a guitar. It took a week.</p>"},
    {"title": "Design", "level": 3, "html": "<p>The team began in 1989. They wanted a quiet game. "
                                            "Every level was drawn on graph paper. The rest is history.</p>"},
    {"title": "Graphics", "level": 3, "html": "<p>The sprites were drawn by a painter.</p>"},
    {"title": "Soundtrack", "level": 2, "html": "<ul><li>Track one</li></ul>"},
    {"title": "Reception", "level": 2, "html": "<p>Critics liked it.</p>"},
]


class MakingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")

    def item(self, qid, label, facts, catalog=True):
        if catalog:
            self.st.run("INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, links, enwiki) "
                        "VALUES('gb',?,?,'[]',1992,10,?)", (qid, label, label))
        self.st.run("INSERT OR REPLACE INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?,?,'',?,?,?)",
                    (qid, label, label, json.dumps({"facts": facts}), time.time()))

    def article(self, title, sections):
        self.st.run("INSERT OR REPLACE INTO articles(title, lead, sections, fetched_at, checked_at) VALUES(?, '', ?, ?, ?)",
                    (title, json.dumps(sections), time.time(), time.time()))

    def test_quotes_stop_at_three_sentences_and_skip_lists(self):
        self.assertEqual(making.quote("<p>One. Two. Three. Four.</p>"), "One. Two. Three.")
        self.assertEqual(making.quote("<ul><li>Track one</li></ul>"), "")
        long = "<p>" + " ".join(f"Sentence number {i} goes on {'and on ' * 50}." for i in range(3)) + "</p>"
        self.assertEqual(making.quote(long).count("Sentence"), 1)  # one sentence even past QUOTE_MAX, never two

    def test_the_making_of_its_art_and_its_music(self):
        kondo = {"id": "Q500"}
        self.item("Q2", "Comet Garden", {"P86": [kondo], "P941": [{"id": "Q3"}, {"id": "Q77"}]})
        self.item("Q3", "Orbit", {"P86": [kondo]})
        self.item("Q77", "A Film", {}, catalog=False)
        self.st.run("INSERT INTO labels(qid, label, fetched_at) VALUES('Q500', 'Koji Kondo', 0)")
        for key, q in ((COMET, "Q2"), (ORBIT, "Q3")):
            self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, ?, 'title', 0)", (key, q))
        self.article("Comet Garden", SECTIONS)
        b = self.svc.behind(COMET)
        m = b["making"]
        # The Development heading has no prose of its own: its first subsection that isn't the music
        # or the art, three sentences of it.
        self.assertEqual((m["title"], m["at"]), ("Development", 3))
        self.assertEqual(m["quote"], "The team began in 1989. They wanted a quiet game. Every level was drawn on graph paper.")
        self.assertEqual(m["works"][0]["label"], "Inspired by")
        self.assertEqual([g.get("key") for g in m["works"][0]["games"]], [ORBIT, None])  # yours, then a film
        self.assertEqual(m["works"][0]["games"][1]["name"], "A Film")
        self.assertEqual((b["art"]["title"], b["art"]["quote"]), ("Graphics", "The sprites were drawn by a painter."))
        mu = b["music"]
        self.assertEqual(mu["composers"], [{"qid": "Q500", "name": "Koji Kondo", "games": 2}])
        self.assertEqual((mu["title"], mu["at"]), ("Music", 2))
        self.assertTrue(mu["quote"].startswith("Koji Kondo wrote the music"))

    def test_nothing_to_tell_is_nothing(self):
        self.assertEqual(self.svc.behind(COMET), {})  # not matched
        self.item("Q2", "Comet Garden", {})
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q2', 'title', 0)", (COMET,))
        self.article("Comet Garden", [{"title": "Reception", "level": 2, "html": "<p>Fine.</p>"}])
        self.assertEqual(self.svc.behind(COMET), {})


if __name__ == "__main__":
    unittest.main()
