import io
import json
import re
import unittest
import urllib.error
from pathlib import Path

from linernotes.wiki import client, wikidata, wikipedia

FIX = Path(__file__).parent / "fixtures"


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def clock(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


class Resp(io.BytesIO):
    def __init__(self, body, headers=None):
        super().__init__(body)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class ClientTest(unittest.TestCase):
    def test_contact_is_required(self):
        with self.assertRaises(client.ContactMissing):
            client.Polite("")
        with self.assertRaises(ValueError):
            client.Polite("me (twice)")

    def test_user_agent_names_the_program_and_the_contact(self):
        ua = client.user_agent("ops@example.org")
        self.assertRegex(ua, r"^LinerNotes/\S+ \(ops@example\.org\) Python-urllib/")

    def test_requests_are_paced(self):
        fc = FakeClock()
        sent = []

        def opener(req, timeout):
            sent.append((fc.now, req.get_header("User-agent")))
            return Resp(b"{}")
        c = client.Polite("ops@example.org", min_interval=2.0, opener=opener,
                          sleep=fc.sleep, clock=fc.clock)
        for _ in range(3):
            c.json("https://example.org/api")
        times = [t for t, _ in sent]
        self.assertEqual(times[1] - times[0], 2.0)
        self.assertEqual(times[2] - times[1], 2.0)
        self.assertTrue(all("ops@example.org" in ua for _, ua in sent))

    def test_interval_has_a_floor(self):
        c = client.Polite("ops@example.org", min_interval=0.01)
        self.assertEqual(c.min_interval, client.MIN_INTERVAL_FLOOR)

    def test_429_waits_for_retry_after(self):
        fc = FakeClock()
        calls = []

        def opener(req, timeout):
            calls.append(fc.now)
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {"Retry-After": "30"}, None)
            return Resp(b'{"ok": 1}')
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock)
        self.assertEqual(c.json("https://example.org/api"), {"ok": 1})
        self.assertGreaterEqual(calls[1] - calls[0], 30)

    def test_contact_must_be_reachable(self):
        for bad in ("x", "me", "example.org"):
            with self.assertRaises(ValueError, msg=bad):
                client.user_agent(bad)
        client.user_agent("https://example.org/about")
        client.user_agent("User:Comet Gardener")
        self.assertIn("(User:Comet Gardener; ops@example.org)",
                      client.user_agent("User:Comet Gardener;ops@example.org"))
        for bad in ("User:A; nobody", "a@b.org; ; c@d.org", "a@b.org;b@c.org;c@d.org;d@e.org"):
            with self.assertRaises(ValueError, msg=bad):
                client.user_agent(bad)

    def test_gzip(self):
        import gzip
        opener = lambda req, timeout: Resp(gzip.compress(b'{"ok": 1}'), {"Content-Encoding": "gzip"})
        fc = FakeClock()
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock)
        self.assertEqual(c.json("https://example.org/api"), {"ok": 1})

    def test_a_long_retry_after_closes_the_gate(self):
        fc = FakeClock()
        calls = []

        def opener(req, timeout):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {"Retry-After": "3600"}, None)
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock,
                          wall=lambda: fc.now)
        with self.assertRaises(client.Unavailable):
            c.json("https://example.org/api")
        with self.assertRaises(client.Unavailable):
            c.json("https://example.org/api")
        self.assertEqual(len(calls), 1)
        fc.now += 3601
        with self.assertRaises(client.Unavailable):
            c.json("https://example.org/api")  # asks again, is told again
        self.assertEqual(len(calls), 2)

    def test_absurd_retry_after_values(self):
        self.assertEqual(client._retry_after("inf", 5), 5)
        self.assertEqual(client._retry_after("nan", 5), 5)
        self.assertEqual(client._retry_after("1e300", 5), client.MAX_CLOSED)

    def test_fixing_the_contact_after_a_403_reopens(self):
        def opener(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        fc = FakeClock()
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock,
                          wall=lambda: fc.now)
        with self.assertRaises(client.Unavailable):
            c.json("https://example.org/api")
        c.configure("https://example.org/about", 1.0)
        self.assertEqual(c.gate.closed_until, 0.0)

    def test_garbage_is_a_wiki_error(self):
        fc = FakeClock()
        c = client.Polite("ops@example.org", opener=lambda req, timeout: Resp(b"<html>"),
                          sleep=fc.sleep, clock=fc.clock)
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/api")
        c = client.Polite("ops@example.org", sleep=fc.sleep, clock=fc.clock,
                          opener=lambda req, timeout: Resp(b"\x1f\x8bjunk", {"Content-Encoding": "gzip"}))
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/api")

    def test_retry_after_as_a_date(self):
        self.assertAlmostEqual(client._retry_after("Thu, 01 Jan 2026 00:02:00 GMT", 5,
                                                   wall=lambda: 1767225600.0), 120.0)

    def test_403_stops_everything(self):
        calls = []

        def opener(req, timeout):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        fc = FakeClock()
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock,
                          wall=lambda: fc.now)
        for _ in range(3):
            with self.assertRaises(client.Unavailable):
                c.json("https://example.org/api")
        self.assertEqual(len(calls), 1)

    def test_repeated_give_ups_close_the_gate(self):
        calls = []

        def opener(req, timeout):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", {}, None)
        fc = FakeClock()
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock,
                          wall=lambda: fc.now, max_tries=2)
        for _ in range(client.GIVE_UPS - 1):
            with self.assertRaises(client.WikiError):
                c.json("https://example.org/api")
        with self.assertRaises(client.Unavailable):
            c.json("https://example.org/api")
        n = len(calls)
        with self.assertRaises(client.Unavailable):
            c.json("https://example.org/api")
        self.assertEqual(len(calls), n)

    def test_slow_action_api_requests_are_followed_by_a_longer_pause(self):
        fc = FakeClock()
        sent = []

        def opener(req, timeout):
            sent.append(fc.now)
            fc.now += 1.5
            return Resp(b"{}")
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock)
        c.json("https://www.wikidata.org/w/api.php")
        c.json("https://www.wikidata.org/w/api.php")
        self.assertGreaterEqual(sent[1] - sent[0], 1.5 + client.SLOW_PAUSE)

    def test_one_client_paces_after_a_settings_change(self):
        c = client.Polite("ops@example.org", min_interval=1.0)
        gate = c.gate
        c.configure("other@example.org", 3.0)
        self.assertIs(c.gate, gate)
        self.assertEqual(c.min_interval, 3.0)
        self.assertIn("other@example.org", c.agent)

    def test_404_is_not_retried(self):
        calls = []

        def opener(req, timeout):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        fc = FakeClock()
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock)
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/api")
        self.assertEqual(len(calls), 1)

    def test_query_service_lag_waits_once_then_reads(self):
        fc = FakeClock()
        urls = []

        def opener(req, timeout):
            urls.append(req.full_url)
            if "maxlag" in req.full_url:
                return Resp(json.dumps({"error": {"code": "maxlag", "lag": 12,
                                                  "type": "wikibase-queryservice"}}).encode())
            return Resp(b'{"entities": {}}')
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock)
        c.json("https://www.wikidata.org/w/api.php", {"action": "wbgetentities", "maxlag": "5"})
        self.assertEqual(len(urls), 2)
        self.assertIn("maxlag=5", urls[0])
        self.assertNotIn("maxlag", urls[1])
        self.assertGreaterEqual(sum(fc.slept), 12)

    def test_database_lag_keeps_maxlag(self):
        fc = FakeClock()
        urls = []

        def opener(req, timeout):
            urls.append(req.full_url)
            if len(urls) == 1:
                return Resp(json.dumps({"error": {"code": "maxlag", "lag": 6, "type": "db"}}).encode())
            return Resp(b"{}")
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock)
        c.json("https://en.wikipedia.org/w/api.php", {"action": "query", "maxlag": "5"})
        self.assertIn("maxlag=5", urls[1])


class WikipediaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = wikipedia.reduce((FIX / "tennis-for-two.html").read_text())

    def all_html(self):
        return self.doc["lead"] + "".join(s["html"] for s in self.doc["sections"])

    def test_lead_and_sections(self):
        self.assertTrue(self.doc["lead"].startswith("<p><i><b>Tennis for Two</b></i>"))
        titles = [s["title"] for s in self.doc["sections"]]
        self.assertEqual(titles[:3], ["Development", "Presentation", "Legacy"])
        for gone in ("References", "External links", "Sources", "See also"):
            self.assertNotIn(gone, titles)
        self.assertGreater(self.doc["words"], 800)

    def test_only_safe_markup_survives(self):
        html = self.all_html()
        tags = set(re.findall(r"</?([a-z0-9]+)", html))
        self.assertLessEqual(tags, set(wikipedia.KEEP.values()))
        attrs = set(re.findall(r"\s([a-z-]+)=", html))
        self.assertLessEqual(attrs, {"href", "data-wiki"})
        self.assertNotRegex(html, r"\[\d+\]")  # citation markers
        for href in re.findall(r'href="([^"]+)"', html):
            self.assertRegex(href, r"^https?://")

    def test_hostile_markup_is_dropped(self):
        doc = wikipedia.reduce(
            '<body><section><p onclick="x()">Hi <a href="javascript:alert(1)" rel="mw:ExtLink">there</a>'
            '<img src=x onerror=alert(1)><script>alert(1)</script><style>p{}</style>'
            '<a rel="mw:WikiLink" href="./Pong">Pong</a></p></section></body>')
        self.assertEqual(doc["lead"], '<p>Hi there<a href="https://en.wikipedia.org/wiki/Pong" '
                                      'data-wiki="Pong">Pong</a></p>')

    def test_text_is_escaped(self):
        doc = wikipedia.reduce("<body><p>a &lt;script&gt; b</p></body>")
        self.assertEqual(doc["lead"], "<p>a &lt;script&gt; b</p>")

    def test_revisions_maps_redirects_back(self):
        class C:
            def json(self, url, params, retry=None):
                return {"query": {
                    "normalized": [{"from": "tennis for Two", "to": "Tennis for Two"}],
                    "redirects": [{"from": "Spacewar", "to": "Spacewar!"}],
                    "pages": [{"title": "Tennis for Two", "lastrevid": 5},
                              {"title": "Spacewar!", "lastrevid": 7},
                              {"title": "Gone", "missing": True}]}}
        revs = wikipedia.revisions(C(), ["tennis for Two", "Spacewar", "Gone"])
        self.assertEqual(revs, {"tennis for Two": 5, "Spacewar": 7, "Gone": None})


class WikidataTest(unittest.TestCase):
    def test_catalog(self):
        raw = json.loads((FIX / "sparql-pdp1.json").read_text())

        class C:
            def json(self, url, params, retry=None):
                self.query = params["query"]
                return raw
        c = C()
        cat = wikidata.catalog(c, ["Q1758866"])
        self.assertIn("wd:Q1758866", c.query)
        spacewar = next(x for x in cat if x["qid"] == "Q782919")
        self.assertEqual(spacewar["enwiki"], "Spacewar!")
        self.assertEqual(spacewar["year"], 1962)
        self.assertIn("Spacewar", spacewar["names"])
        self.assertEqual(len(spacewar["names"]), len(set(spacewar["names"])))

    def test_catalog_query_rejects_odd_ids(self):
        q = wikidata.catalog_query(["Q1", "Q2 } DELETE {", "P31"])
        self.assertIn("wd:Q1 ", q + " ")
        self.assertNotIn("DELETE", q)
        self.assertNotIn("wd:P31", q)

    def test_facts_of(self):
        ent = {"claims": {
            "P178": [{"rank": "normal", "mainsnak": {"datavalue": {"type": "wikibase-entityid",
                                                                    "value": {"id": "Q1"}}}}],
            "P86": [{"rank": "deprecated", "mainsnak": {"datavalue": {"type": "wikibase-entityid",
                                                                       "value": {"id": "Q9"}}}}],
            "P577": [{"rank": "normal",
                      "mainsnak": {"datavalue": {"type": "time", "value": {
                          "time": "+1989-04-21T00:00:00Z", "precision": 11}}},
                      "qualifiers": {"P291": [{"datavalue": {"value": {"id": "Q17"}}}]}},
                     {"rank": "normal",
                      "mainsnak": {"datavalue": {"type": "time", "value": {
                          "time": "+1990-00-00T00:00:00Z", "precision": 9}}}}],
            "P5794": [{"mainsnak": {"datavalue": {"type": "string", "value": "comet-garden--1"}}}],
            "P999999": [{"mainsnak": {"datavalue": {"type": "string", "value": "ignored"}}}],
        }}
        facts, refs, ids = wikidata.facts_of(ent)
        self.assertEqual(facts["P178"], [{"id": "Q1"}])
        self.assertNotIn("P86", facts)
        self.assertEqual(facts["P577"][0], {"date": "1989-04-21", "places": ["Q17"]})
        self.assertEqual(facts["P577"][1], {"date": "1990"})
        self.assertEqual(refs, {"Q1", "Q17"})
        self.assertEqual(ids, {"P5794": "comet-garden--1"})

    def test_article_title(self):
        self.assertEqual(wikidata.article_title("https://en.wikipedia.org/wiki/Link%27s_Awakening"),
                         "Link's Awakening")
        self.assertIsNone(wikidata.article_title("https://de.wikipedia.org/wiki/X"))


if __name__ == "__main__":
    unittest.main()
