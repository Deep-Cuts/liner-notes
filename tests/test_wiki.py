import io
import json
import re
import threading
import time
import unittest
import urllib.error
from unittest import mock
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


def until(check, timeout=5.0):
    """Wait for another thread to get somewhere; fail rather than hang."""
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting")
        time.sleep(0.002)


class GateTest(unittest.TestCase):
    """Interactive requests go first, and the gate still sends one at a time."""

    def client(self, opener, **kw):
        c = client.Polite("ops@example.org", opener=opener, gate=client.Gate(floor=0.0), **kw)
        c.min_interval = 0.0  # real clocks here: keep the test fast
        return c

    def run_in_thread(self, fn, *a, **kw):
        t = threading.Thread(target=fn, args=a, kwargs=kw, daemon=True)
        t.start()
        return t

    def test_an_interactive_request_goes_before_queued_background_ones(self):
        sent = []
        first_out = threading.Event()

        def opener(req, timeout):
            sent.append(req.full_url.rsplit("/", 1)[-1])
            if sent == ["first"]:
                first_out.wait(5)  # hold the turn while the others line up
            return Resp(b"{}")
        c = self.client(opener)
        gate = c.gate
        threads = [self.run_in_thread(c.json, "https://example.org/first")]
        until(lambda: gate.busy)
        threads.append(self.run_in_thread(c.json, "https://example.org/sync1"))
        until(lambda: gate.waiting() == (0, 1))
        threads.append(self.run_in_thread(c.json, "https://example.org/sync2"))
        until(lambda: gate.waiting() == (0, 2))
        threads.append(self.run_in_thread(c.interactive().json, "https://example.org/page"))
        until(lambda: gate.waiting() == (1, 2))
        first_out.set()
        for t in threads:
            t.join(5)
        self.assertEqual(sent, ["first", "page", "sync1", "sync2"])

    def test_a_sleeping_background_request_does_not_block_an_interactive_one(self):
        sent = []
        wake = threading.Event()
        c = self.client(lambda req, timeout: sent.append(req.full_url.rsplit("/", 1)[-1]) or Resp(b"{}"),
                        sleep=lambda s: wake.wait(s))
        c.min_interval = 60.0  # the sync's next request is a minute away
        c.json("https://example.org/sync1")
        waiting = self.run_in_thread(c.json, "https://example.org/sync2")
        until(lambda: c.gate.waiting() == (0, 1))  # in line, asleep
        started = time.monotonic()
        c.interactive().json("https://example.org/page")
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(sent, ["sync1", "page"])
        self.assertTrue(waiting.is_alive())
        c.gate.background_at = 0.0
        wake.set()
        waiting.join(5)
        self.assertEqual(sent, ["sync1", "page", "sync2"])

    def test_requests_never_overlap(self):
        spans = []
        lock = threading.Lock()
        flying = [0, 0]  # now, most at once

        def opener(req, timeout):
            with lock:
                flying[0] += 1
                flying[1] = max(flying)
            start = time.monotonic()
            time.sleep(0.002)
            end = time.monotonic()
            with lock:
                flying[0] -= 1
                spans.append((start, end))
            return Resp(b"{}")
        c = self.client(opener)

        def work(n):
            for i in range(5):
                if (n + i) % 2:
                    c.interactive().json(f"https://example.org/{n}/{i}")
                else:
                    c.json(f"https://example.org/{n}/{i}")
        threads = [self.run_in_thread(work, n) for n in range(8)]
        for t in threads:
            t.join(10)
        self.assertEqual(len(spans), 40)
        self.assertEqual(flying[1], 1)
        spans.sort()
        self.assertTrue(all(b[0] >= a[1] for a, b in zip(spans, spans[1:])))

    def test_a_retry_backing_off_does_not_keep_other_people_waiting(self):
        sent = []
        backing_off = threading.Event()
        let_go = threading.Event()

        def opener(req, timeout):
            what = req.full_url.rsplit("/", 1)[-1]
            sent.append(what)
            if what == "page" and sent.count("page") == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", {}, None)
            return Resp(b"{}")

        def page_sleep(s):  # the failing read's own back-off lasts until let go
            backing_off.set()
            let_go.wait(5)
        gate = client.Gate(floor=0.0)
        page = client.Polite("ops@example.org", opener=opener, gate=gate, sleep=page_sleep)
        search = client.Polite("ops@example.org", opener=opener, gate=gate)
        page.min_interval = search.min_interval = 0.0
        with mock.patch.object(client, "BACKOFF", 0.01):
            reading = self.run_in_thread(page.interactive().json, "https://example.org/page")
            until(backing_off.is_set)
            started = time.monotonic()
            search.interactive().json("https://example.org/search")
            self.assertLess(time.monotonic() - started, 1.0)
            self.assertEqual(sent, ["page", "search"])
            let_go.set()
            reading.join(5)
        self.assertEqual(sent, ["page", "search", "page"])

    def test_a_caller_in_line_gives_up_when_the_gate_closes(self):
        sent = []
        first_out = threading.Event()

        def opener(req, timeout):
            sent.append(req.full_url.rsplit("/", 1)[-1])
            first_out.wait(5)
            return Resp(b"{}")
        c = self.client(opener)
        failures = []

        def ask():
            try:
                c.interactive().json("https://example.org/page")
            except client.Unavailable as e:
                failures.append(e)
        flying = self.run_in_thread(c.json, "https://example.org/sync")
        until(lambda: c.gate.busy)
        waiting = self.run_in_thread(ask)
        until(lambda: c.gate.waiting() == (1, 0))
        c.gate.close(60, "Wikimedia asked Liner Notes to wait 1 minutes.")
        waiting.join(5)
        # It gave up at once, while the request ahead of it was still out.
        self.assertTrue(flying.is_alive())
        self.assertEqual(len(failures), 1)
        first_out.set()
        flying.join(5)
        self.assertEqual(sent, ["sync"])
        self.assertEqual(c.gate.waiting(), (0, 0))

    def test_an_impatient_caller_is_told_instead_of_kept_waiting(self):
        fc = FakeClock()
        sent = []

        def opener(req, timeout):
            sent.append(req.full_url)
            if len(sent) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {"Retry-After": "120"}, None)
            return Resp(b"{}")
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock, max_tries=1)
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/sync")
        with self.assertRaises(client.Busy) as e:
            c.interactive(patience=client.PATIENCE).json("https://example.org/search")
        self.assertIn("more seconds", str(e.exception))
        self.assertEqual((len(sent), fc.slept), (1, []))
        c.interactive().json("https://example.org/page")  # a page read in the background waits it out
        self.assertEqual(len(sent), 2)

    def test_interactive_needs_only_the_floor(self):
        fc = FakeClock()
        sent = []

        def opener(req, timeout):
            sent.append(fc.now)
            return Resp(b"{}")
        c = client.Polite("ops@example.org", min_interval=2.0, opener=opener,
                          sleep=fc.sleep, clock=fc.clock)
        c.json("https://example.org/sync")
        c.interactive().json("https://example.org/page")
        c.json("https://example.org/sync")
        self.assertEqual(sent[1] - sent[0], client.MIN_INTERVAL_FLOOR)
        self.assertEqual(sent[2] - sent[1], 2.0)  # the sync keeps its own pace after it

    def test_interactive_requests_send_no_maxlag(self):
        fc = FakeClock()
        urls = []
        c = client.Polite("ops@example.org", sleep=fc.sleep, clock=fc.clock,
                          opener=lambda req, timeout: urls.append(req.full_url) or Resp(b"{}"))
        c.interactive().json("https://www.wikidata.org/w/api.php", {"action": "wbgetentities", "maxlag": "5"})
        c.json("https://www.wikidata.org/w/api.php", {"action": "wbgetentities", "maxlag": "5"})
        self.assertNotIn("maxlag", urls[0])
        self.assertIn("maxlag=5", urls[1])

    def test_retry_after_and_a_closed_gate_bind_interactive_requests_too(self):
        fc = FakeClock()
        sent = []

        def opener(req, timeout):
            sent.append(fc.now)
            if len(sent) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {"Retry-After": "30"}, None)
            if len(sent) == 3:
                raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
            return Resp(b"{}")
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock,
                          wall=lambda: fc.now, max_tries=1)
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/sync")
        c.interactive().json("https://example.org/page")
        self.assertGreaterEqual(sent[1] - sent[0], 30)
        with self.assertRaises(client.Unavailable):
            c.json("https://example.org/sync")
        with self.assertRaises(client.Unavailable):
            c.interactive().json("https://example.org/page")
        self.assertEqual(len(sent), 3)

    def test_a_background_back_off_holds_back_only_background_work(self):
        fc = FakeClock()
        sent = []

        def opener(req, timeout):
            sent.append(fc.now)
            if len(sent) <= 2:
                raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", {}, None)
            return Resp(b"{}")
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock, max_tries=2)
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/sync")  # backs off 5 s, then 10 s
        c.interactive().json("https://example.org/page")
        c.json("https://example.org/sync")
        _, failed, page, sync = sent
        # A person waits only the documented least; the sync waits out its whole back-off.
        self.assertGreaterEqual(page - failed, client.BACKOFF)
        self.assertLess(page - failed, 10.0)
        self.assertGreaterEqual(sync - failed, 10.0)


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
