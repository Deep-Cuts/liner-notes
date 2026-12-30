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

    def test_the_query_service_is_given_its_60_s(self):
        fc = FakeClock()
        waited = []

        def opener(req, timeout):
            waited.append(timeout)
            return Resp(b"{}")
        c = client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock)
        c.json("https://www.wikidata.org/w/api.php")
        c.json("https://query.wikidata.org/sparql", {"query": "SELECT ?item WHERE {}"})
        self.assertEqual(waited, [30.0, client.QUERY_TIMEOUT])
        self.assertGreater(client.QUERY_TIMEOUT, 60)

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

    def test_an_answer_cut_short_is_asked_for_again(self):
        import gzip
        import http.client
        whole = gzip.compress(b'{"ok": 1}')
        cut = [lambda: Resp(b'{"ok"', {"Content-Length": "9"}),
               lambda: Resp(whole[:-12], {"Content-Encoding": "gzip", "Content-Length": str(len(whole))})]

        def broken():
            raise http.client.IncompleteRead(b"{")
        cut.append(broken)
        for first in cut:
            answers = [first, lambda: Resp(whole, {"Content-Encoding": "gzip", "Content-Length": str(len(whole))})]
            fc = FakeClock()
            c = client.Polite("ops@example.org", opener=lambda req, timeout: answers.pop(0)(),
                              sleep=fc.sleep, clock=fc.clock)
            self.assertEqual(c.json("https://example.org/api"), {"ok": 1})
        c = client.Polite("ops@example.org", sleep=fc.sleep, clock=fc.clock, max_tries=1,
                          opener=lambda req, timeout: Resp(whole[:-12], {"Content-Encoding": "gzip"}))
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/api")

    def test_a_short_retry_after_still_waits_five_seconds(self):
        fc = FakeClock()
        sent = []

        def opener(req, timeout):
            sent.append(fc.now)
            if len(sent) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {"Retry-After": "0"}, None)
            return Resp(b"{}")
        client.Polite("ops@example.org", opener=opener, sleep=fc.sleep, clock=fc.clock).json("https://example.org/api")
        self.assertGreaterEqual(sent[1] - sent[0], client.BACKOFF)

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

    def test_a_job_stopped_while_it_waits_for_its_turn_sends_nothing(self):
        fc = FakeClock()
        sent = []
        stop = threading.Event()

        def sleep(s):  # the job is stopped while it waits out a maxlag hold
            fc.sleep(s)
            stop.set()

        def opener(req, timeout):
            sent.append(req.full_url)
            return Resp(b"{}")
        c = client.Polite("ops@example.org", opener=opener, sleep=sleep, clock=fc.clock)
        c.gate.hold(fc.clock, background=60, why="Wikidata is behind")
        api = "https://www.wikidata.org/w/api.php"
        with client.stop_on(stop):
            with self.assertRaises(client.Stopped):
                c.json(api, {"action": "query"})
            self.assertEqual((sent, c.gate.spent), ([], 0))  # not sent, not counted
            c.interactive().json(api, {"action": "query"})  # a person's read still goes
        self.assertEqual(len(sent), 1)
        c.json(api, {"action": "query"})  # the turn was given back: outside the job, background goes
        self.assertEqual((len(sent), c.gate.spent), (2, 1))


def until(check, timeout=5.0):
    """Wait for another thread to get somewhere; fail rather than hang."""
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting")
        time.sleep(0.002)


class GateTest(unittest.TestCase):
    """Interactive requests go first, and the gate still sends one at a time."""

    def test_today_names_the_day_and_its_count(self):
        gate = client.Gate()
        now = time.time()
        gate.day, gate.spent = client._day(now), 12
        self.assertEqual(gate.today(lambda: now), (client._day(now), 12))
        tomorrow = now + 86400 + 3600
        self.assertEqual(gate.today(lambda: tomorrow), (client._day(tomorrow), 0))  # a new day starts at 0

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
        c.gate.last_done = float("-inf")  # the minute is up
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

    def test_an_impatient_caller_does_not_wait_out_a_long_answer(self):
        asked, go = threading.Event(), threading.Event()

        def opener(req, timeout):
            asked.set()
            go.wait(10)
            return Resp(b"{}")
        c = client.Polite("ops@example.org", opener=opener)
        t = threading.Thread(target=c.json, args=("https://example.org/query",))
        t.start()
        asked.wait(5)
        try:
            with self.assertRaises(client.Busy):
                c.interactive(patience=0.05).json("https://example.org/search")
        finally:
            go.set()
            t.join(10)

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


def local(*when):
    """A local wall-clock time, so day boundaries hold in any time zone."""
    return time.mktime((*when, 0, 0, 0, -1)[:9])


class PaceTest(unittest.TestCase):
    """Background work slows while someone uses the page, after a 429 or 503,
    and after a query; it stops for the day at the ceiling. Interactive
    requests keep their own pace and are never counted."""

    def setUp(self):
        self.fc = FakeClock()
        self.fc.now = local(2026, 12, 11, 14, 0, 0)
        self.sent = []
        self.answers = []  # exceptions to raise, or seconds a request takes, in order

    def opener(self, req, timeout):
        self.sent.append((self.fc.now, req.full_url.rsplit("/", 1)[-1]))
        if self.answers:
            a = self.answers.pop(0)
            if isinstance(a, Exception):
                raise a
            self.fc.now += a
        return Resp(b"{}")

    def client(self, **kw):
        fc = self.fc
        return client.Polite("ops@example.org", opener=self.opener, sleep=fc.sleep,
                             clock=fc.clock, wall=fc.clock, **kw)

    def gaps(self):
        times = [t for t, _ in self.sent]
        return [round(b - a, 3) for a, b in zip(times, times[1:])]

    def test_background_slows_while_someone_is_using_the_page(self):
        c = self.client(min_interval=1.0)
        c.json("https://example.org/sync")
        c.json("https://example.org/sync")
        touched = self.fc.now
        c.gate.touch(self.fc.clock)  # a page asked for something
        c.json("https://example.org/sync")
        c.interactive().json("https://example.org/page")
        c.json("https://example.org/sync")
        self.assertEqual(self.gaps(), [1.0, 3.0, 0.5,
                                       3.0])
        # Nobody has clicked since: still active until two minutes have passed.
        self.fc.now = touched + 120 - 2
        for _ in range(3):
            c.json("https://example.org/sync")
        self.assertEqual(self.gaps()[-2:], [3.0, 1.0])

    def test_a_slower_setting_is_not_sped_up_by_activity(self):
        c = self.client(min_interval=5.0)
        c.gate.touch(self.fc.clock)
        c.json("https://example.org/sync")
        c.json("https://example.org/sync")
        self.assertEqual(self.gaps(), [5.0])

    def test_someone_arriving_mid_wait_slows_the_next_request(self):
        c = self.client(min_interval=1.0)
        c.json("https://example.org/sync")
        naps = []

        def sleep(s):  # a page is opened while the sync sleeps out its second
            naps.append(s)
            if len(naps) == 1:
                c.gate.touch(self.fc.clock)
            self.fc.sleep(s)
        c._sleep = sleep
        c.json("https://example.org/sync")
        self.assertEqual(self.gaps(), [3.0])

    def test_never_more_than_two_a_second(self):
        c = self.client(min_interval=0.01)
        for _ in range(3):
            c.json("https://example.org/sync")
            c.interactive().json("https://example.org/page")
        self.assertTrue(all(g >= 0.5 for g in self.gaps()), self.gaps())

    def test_a_day_has_a_ceiling_for_background_work(self):
        self.fc.now = local(2026, 12, 11, 23, 0, 0)
        c = self.client(min_interval=1.0)
        c.gate.ceiling = 3
        for _ in range(3):
            c.json("https://example.org/sync")
        with self.assertRaises(client.Spent) as e:
            c.json("https://example.org/sync")
        self.assertEqual(e.exception.until, local(2026, 12, 12, 0, 0, 0))
        self.assertIn("3 background requests today", str(e.exception))
        self.assertIn("at midnight, server time", str(e.exception))
        self.assertIsInstance(e.exception, client.Unavailable)  # a sync stops for it
        self.assertEqual(c.gate.pause(self.fc.clock, self.fc.clock),
                         ("Today's 3 background requests to Wikimedia are used up",
                          local(2026, 12, 12, 0, 0, 0)))
        # A person waiting is still served, and not counted.
        c.interactive().json("https://example.org/page")
        c.interactive().json("https://example.org/page")
        self.assertEqual((len(self.sent), c.gate.spent), (5, 3))
        self.fc.now = local(2026, 12, 12, 0, 0, 1)
        self.assertIsNone(c.gate.pause(self.fc.clock, self.fc.clock))
        c.json("https://example.org/sync")
        self.assertEqual(len(self.sent), 6)
        self.assertEqual(c.gate.spent, 1)

    def test_the_daily_ceiling_is_ten_thousand(self):
        gate = client.Gate(floor=0.0)
        wall = self.fc.clock
        gate.day, gate.spent = client._day(wall()), 9999
        gate.acquire(False, self.fc.clock, self.fc.sleep, wall)
        gate.release(self.fc.clock)
        self.assertEqual(gate.spent, 10000)
        with self.assertRaises(client.Spent):
            gate.acquire(False, self.fc.clock, self.fc.sleep, wall)
        gate.acquire(True, self.fc.clock, self.fc.sleep, wall)  # a person waiting still goes

    def test_a_clock_set_back_keeps_the_count_but_a_wrong_date_doesnt(self):
        c = self.client(min_interval=1.0)
        c.json("https://example.org/sync")
        c.json("https://example.org/sync")
        self.fc.now -= 86400
        c.json("https://example.org/sync")
        self.assertEqual(c.gate.spent, 3)
        # A start with the clock a year ahead: its count held every day until then to one ceiling.
        self.fc.now -= 365 * 86400
        c.json("https://example.org/sync")
        self.assertEqual((c.gate.day, c.gate.spent), (client._day(self.fc.now), 1))

    def test_retries_count_against_the_ceiling(self):
        c = self.client(min_interval=1.0)
        c.gate.ceiling = 2
        self.answers = [urllib.error.HTTPError("u", 500, "Error", {}, None)]
        c.json("https://example.org/sync")
        self.assertEqual(c.gate.spent, 2)
        with self.assertRaises(client.Spent):
            c.json("https://example.org/sync")

    def test_half_pace_for_an_hour_after_a_429(self):
        c = self.client(min_interval=1.0)
        self.answers = [urllib.error.HTTPError("u", 429, "Too Many", {"Retry-After": "30"}, None)]
        refused = self.fc.now
        c.json("https://example.org/sync")  # waits out the 30 s, then reads
        c.json("https://example.org/sync")
        c.interactive().json("https://example.org/page")
        c.json("https://example.org/sync")
        gaps = self.gaps()
        self.assertGreaterEqual(gaps[0], 30)
        self.assertEqual(gaps[1:], [2.0, 0.5, 2.0])
        # The hour starts once the 30 s are over.
        self.fc.now = refused + 30 + 3600 - 10
        c.json("https://example.org/sync")
        c.json("https://example.org/sync")
        self.assertEqual(self.gaps()[-1], 2.0)
        self.fc.now = refused + 30 + 3600
        c.json("https://example.org/sync")
        c.json("https://example.org/sync")
        self.assertEqual(self.gaps()[-1], 1.0)

    def test_half_pace_after_a_503_too_and_also_while_active(self):
        c = self.client(min_interval=1.0)
        self.answers = [urllib.error.HTTPError("u", 503, "Unavailable", {}, None)]
        c.json("https://example.org/sync")
        c.gate.touch(self.fc.clock)
        c.json("https://example.org/sync")
        self.assertEqual(self.gaps()[1], 2 * 3.0)

    def test_other_errors_keep_the_pace(self):
        c = self.client(min_interval=1.0)
        self.answers = [urllib.error.HTTPError("u", 500, "Error", {}, None)]
        c.json("https://example.org/sync")
        self.fc.now += 60
        c.json("https://example.org/sync")
        c.json("https://example.org/sync")
        self.assertEqual(self.gaps()[-1], 1.0)

    def test_a_query_rests_as_long_as_it_took(self):
        c = self.client(min_interval=1.0)
        self.answers = [8.0, 0.2, 2.0]
        query = "https://query.wikidata.org/sparql"
        c.json(query)                                   # took 8 s
        c.json("https://www.wikidata.org/w/api.php")    # 8 s after it ended
        c.json(query)                                   # 1 s, the pace (0.2 s, fast)
        c.interactive().json("https://www.wikidata.org/w/api.php")  # only the floor
        c.json("https://www.wikidata.org/w/api.php")    # 5 s after the 2 s query ended
        starts = [t for t, _ in self.sent]
        self.assertEqual(round(starts[1] - (starts[0] + 8.0), 3), 8.0)
        self.assertEqual(round(starts[2] - (starts[1] + 0.2), 3), 1.0)
        self.assertEqual(round(starts[3] - (starts[2] + 2.0), 3), 0.5)
        # Not the query's rest plus the pace, nor plus the slow Action API pause.
        self.assertEqual(round(starts[4] - (starts[2] + 2.0), 3), 5.0)

    def test_a_pause_is_told_in_words(self):
        c = self.client(min_interval=1.0, max_tries=1)
        self.answers = [urllib.error.HTTPError("u", 429, "Too Many", {"Retry-After": "120"}, None)]
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/sync")
        why, until = c.gate.pause(self.fc.clock, self.fc.clock)
        self.assertEqual(why, "Wikimedia asked for a pause")
        self.assertGreaterEqual(until, self.fc.now + 120)
        self.assertLess(until, self.fc.now + 122)  # plus up to a second of jitter

    def test_the_pause_note_clears_when_the_pause_ends(self):
        c = self.client(min_interval=1.0, max_tries=1)
        self.answers = [urllib.error.HTTPError("u", 429, "Too Many", {"Retry-After": "120"}, None)]
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/sync")
        self.assertIsNotNone(c.gate.pause(self.fc.clock, self.fc.clock))
        self.fc.now += 122
        self.assertIsNone(c.gate.pause(self.fc.clock, self.fc.clock))
        c.gate.touch(self.fc.clock)  # the ordinary pace is not a pause
        c.json("https://example.org/sync")
        self.assertIsNone(c.gate.pause(self.fc.clock, self.fc.clock))
        # Its reason went with it: a later hold without one is not explained by it.
        c.gate.hold(self.fc.clock, background=60)
        self.assertIsNone(c.gate.pause(self.fc.clock, self.fc.clock))

    def test_short_holds_are_not_shown(self):
        c = self.client(min_interval=1.0)
        self.answers = [1.0, 30.0]
        query = "https://query.wikidata.org/sparql"
        c.json(query)  # a 5 s rest: too short to explain
        self.assertIsNone(c.gate.pause(self.fc.clock, self.fc.clock))
        c.json(query)  # a 30 s rest is
        self.assertEqual(c.gate.pause(self.fc.clock, self.fc.clock),
                         ("Giving the Wikidata query service a rest", self.fc.now + 30))
        self.fc.now += 25  # 5 s left
        self.assertIsNone(c.gate.pause(self.fc.clock, self.fc.clock))

    def store(self):
        from linernotes.store import Store
        store = Store(":memory:")
        self.addCleanup(store._memory.close)
        return store

    def restart(self, store):
        c = self.client(min_interval=1.0)
        c.gate.remember(store, wall=self.fc.clock)
        return c

    def test_the_count_survives_a_restart(self):
        store = self.store()
        c = self.restart(store)
        for _ in range(25):
            c.json("https://example.org/sync")
        # Written on the day's first request, then every 20: a restart may forget the last few.
        self.assertEqual(self.restart(store).gate.spent, 21)
        c.gate.ceiling = 25
        with self.assertRaises(client.Spent):
            c.json("https://example.org/sync")
        restarted = self.restart(store)  # the stop for the day is written at once
        self.assertEqual(restarted.gate.spent, 25)
        restarted.gate.ceiling = 25
        with self.assertRaises(client.Spent):
            restarted.json("https://example.org/sync")

    def test_the_half_pace_survives_a_restart_right_after_the_429(self):
        store = self.store()
        c = self.restart(store)
        c.max_tries = 1
        self.answers = [0.0, urllib.error.HTTPError("u", 429, "Too Many", {"Retry-After": "10"}, None)]
        c.json("https://example.org/sync")  # the day's first request: the count is written
        with self.assertRaises(client.WikiError):
            c.json("https://example.org/sync")  # a second later, far from the next regular write
        refused = self.sent[-1][0]
        restarted = self.restart(store)  # no request since the 429
        self.assertEqual(restarted.gate.slow_until, refused + 10 + 3600)
        self.fc.now += 20
        restarted.json("https://example.org/sync")
        restarted.json("https://example.org/sync")
        self.assertEqual(self.gaps()[-1], 2.0)

    def test_the_count_is_written_with_the_turn_given_back_and_not_every_time(self):
        gate = None
        writes = []

        class Store:
            def setting(self, key, default=None):
                return default

            def set_setting(self, key, value):
                writes.append((gate.busy, value["spent"]))
        c = self.client(min_interval=1.0)
        gate = c.gate
        gate.remember(Store(), wall=self.fc.clock)
        for _ in range(45):
            c.json("https://example.org/sync")
            c.interactive().json("https://example.org/page")
        # 45 s: the day's first request, then every 20.
        self.assertEqual(writes, [(False, 1), (False, 21), (False, 41)])
        self.fc.now += 30
        c.json("https://example.org/sync")
        self.assertEqual(writes[-1], (False, 46))  # or every 30 s

    def test_what_a_restart_reads_is_kept_within_reason(self):
        store = self.store()
        today = client._day(self.fc.now)
        store.set_setting(client.BUDGET_KEY, {"day": today, "spent": -40, "slow_until": 1e18})
        gate = self.restart(store).gate
        self.assertEqual(gate.spent, 0)
        self.assertEqual(gate.slow_until, self.fc.now + client.MAX_CLOSED + 3600)
        # A count for an earlier day is not today's ...
        store.set_setting(client.BUDGET_KEY, {"day": "2026-12-10", "spent": 9000})
        c = self.restart(store)
        self.assertEqual(c.gate._count(self.fc.clock), 0)
        # ... nor does it replace today's.
        c.json("https://example.org/sync")
        c.json("https://example.org/sync")
        store.set_setting(client.BUDGET_KEY, {"day": "2026-12-10", "spent": 9000})
        c.gate.remember(store, wall=self.fc.clock)
        self.assertEqual(c.gate._count(self.fc.clock), 2)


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

    def test_text_outside_a_paragraph_is_no_prose(self):
        page = ("<body><section><h2>Reception</h2><b>Reception</b> <p>Reception was <i>warm</i>.</p>Scores"
                "<ul><li>One</li></ul></section></body>")
        good = "<p>Reception was <i>warm</i>.</p><ul><li>One</li></ul>"
        self.assertEqual(wikipedia.reduce(page)["sections"][0]["html"], good)
        # As versions before 2027 kept it.
        self.assertEqual(wikipedia.mend("<p><b>Reception</b> <p>Reception was <i>warm</i>.</p>Scores"
                                        "<ul><li>One</li></ul>"), good)
        self.assertEqual(wikipedia.mend(good), good)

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

        class Same:  # three titles of one page
            def json(self, url, params, retry=None):
                return {"query": {"redirects": [{"from": "Spacewar", "to": "Spacewar!"},
                                                {"from": "Space War", "to": "Spacewar!"}],
                                  "pages": [{"title": "Spacewar!", "lastrevid": 7}]}}
        self.assertEqual(wikipedia.revisions(Same(), ["Spacewar", "Space War", "Spacewar!"]),
                         {"Spacewar": 7, "Space War": 7, "Spacewar!": 7})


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
        self.assertEqual(spacewar["released"], "")  # the fixture predates ?released
        self.assertIn("Spacewar", spacewar["names"])
        self.assertEqual(len(spacewar["names"]), len(set(spacewar["names"])))

    def test_catalog_release_day_against_year_precision(self):
        def game(qid, year=None, dates=None):
            b = {"item": {"value": f"http://www.wikidata.org/entity/{qid}"},
                 "label": {"value": qid}}
            if year is not None:
                b["year"] = {"value": str(year)}
            if dates is not None:
                b["dates"] = {"value": dates}
            return b

        class C:
            def json(self, url, params, retry=None):
                if "?places" in params["query"] or "?hidden" in params["query"]:
                    return {}  # the other names and the hidden games: none
                self.query = params["query"]
                return {"results": {"bindings": [
                    game("Qday", 1980, "1980-05-22/11 1980-01-01/9"),
                    # Known only to the year or the month, stored as 1 January
                    # or the 1st: not a day.
                    game("Qyear", 1981, "1981-01-01/9"),
                    game("Qmonth", 1982, "1982-06-01/10"),
                    game("Qdecade", 1990, "1990-01-01/8"),
                    game("Qnodate", None, None),
                ]}}
        c = C()
        cat = {x["qid"]: x for x in wikidata.catalog(c, ["Q172742"])}
        self.assertEqual(cat["Qday"]["released"], "1980-05-22")
        self.assertEqual(cat["Qday"]["year"], 1980)
        for qid in ("Qyear", "Qmonth", "Qdecade", "Qnodate"):
            self.assertEqual(cat[qid]["released"], "", qid)
        self.assertEqual(cat["Qmonth"]["year"], 1982)
        self.assertIn("?dates", c.query)

    def test_catalog_reads_other_names_and_places_apart(self):
        def item(qid, **values):
            return {"item": {"value": f"http://www.wikidata.org/entity/{qid}"},
                    **{k: {"value": v} for k, v in values.items()}}

        class C:
            queries = []

            def json(self, url, params, retry=None):
                C.queries.append(params["query"])
                if "?hidden" in params["query"]:
                    return {"results": {"bindings": [item("Q1")]}}  # read already
                if "?places" in params["query"]:
                    return {"results": {"bindings": [
                        item("Q1", others=wikidata.SEP.join(["Pocket Monsters Midori", "Pokémon Green",
                                                             "Pokémon Vert", "Pokemon Grün"])),
                        item("Q1", places="Q17 Q17 P31 junk"),
                        item("Q9", others="Not in the catalogue")]}}
                return {"results": {"bindings": [
                    item("Q1", label="Pokémon Green", names="Pokémon Green"), item("Q2", label="Tin Knight")]}}
        cat = {x["qid"]: x for x in wikidata.catalog(C(), ["Q186437", "Q203992"])}
        self.assertEqual(len(C.queries), 3)  # none hidden: no game read by id
        self.assertIn("wd:Q186437, wd:Q203992", C.queries[1])  # releases on this system, or on none named
        self.assertNotIn("DeprecatedRank", C.queries[1])
        self.assertEqual(cat["Q1"]["others"], ["Pocket Monsters Midori", "Pokémon Vert", "Pokemon Grün"])
        self.assertEqual(cat["Q1"]["places"], ["Q17"])
        self.assertEqual((cat["Q2"]["others"], cat["Q2"]["places"]), ([], []))
        self.assertNotIn("Q9", cat)

        class Empty:
            asked = 0

            def json(self, url, params, retry=None):
                Empty.asked += 1
                return {"results": {"bindings": []}}
        self.assertEqual(wikidata.catalog(Empty(), ["Q186437"]), [])
        self.assertEqual(Empty.asked, 1)  # no games, no names to ask for

    def test_other_names_are_latin_letters_only(self):
        for name in ("Pokémon Vert", "Ōkami", "3×3 Eyes", "Rock’n Roll Racing", "Hôtel \u2013 Paris"):
            self.assertTrue(wikidata.LATIN_RE.match(name), name)
        for name in ("ポケットモンスター 緑", "Тетрис 2", "Τέτρις", "Final Fantasy 第7"):
            self.assertFalse(wikidata.LATIN_RE.match(name), name)

    def test_release_day_needs_day_precision(self):
        day = wikidata.release_day
        self.assertEqual(day("1958-10-18/11", 1958), "1958-10-18")
        self.assertEqual(day("1958-10-18/12", 1958), "1958-10-18")  # to the hour is a day too
        self.assertEqual(day("1958-10-18/10", 1958), "")
        self.assertEqual(day("1958-10-01/10", 1958), "")
        self.assertEqual(day("1958-01-01/9", 1958), "")
        self.assertEqual(day("1958-10-18/", 1958), "")
        self.assertEqual(day("1958-10-18", 1958), "")

    def test_release_day_is_the_earliest_in_the_first_year(self):
        day = wikidata.release_day
        self.assertEqual(day("1958-11-02/11 1958-10-18/11 1959-03-01/11", 1958), "1958-10-18")
        # Space Invaders: 1978, but its earliest day is a port's in 1985.
        self.assertEqual(day("1978-06-01/10 1985-04-17/11", 1978), "")
        # A day from the year before the first year can't be the first release either.
        self.assertEqual(day("1957-10-18/11", 1958), "")
        self.assertEqual(day("1958-10-18/11", None), "")
        self.assertEqual(day("", 1958), "")
        self.assertEqual(day(None, 1958), "")
        self.assertEqual(day("1958-02-30/11 -0500-01-02/11 junk 1958-10-18/x", 1958), "")

    def test_release_day_leaves_out_placeholder_days(self):
        day = wikidata.release_day
        self.assertEqual(day("1990-01-01/11", 1990), "")   # Loom
        self.assertEqual(day("1989-12-31/11", 1989), "")   # Rick Dangerous
        self.assertEqual(day("1996-02-29/11", 1996), "")   # Descent II
        self.assertEqual(day("1994-09-30/11", 1994), "")   # Doom II, really out that day
        self.assertEqual(day("1997-02-28/11", 1997), "")
        self.assertEqual(day("1996-02-28/11", 1996), "1996-02-28")  # not the last day in a leap year
        self.assertEqual(day("1994-10-31/11", 1994), "")
        self.assertEqual(day("1994-10-30/11", 1994), "1994-10-30")
        self.assertEqual(day("1994-12-31/11", 1994), "")
        self.assertEqual(day("1994-01-31/11", 1994), "")
        self.assertEqual(day("1994-05-31/11", 1994), "")
        self.assertEqual(day("1994-01-02/11", 1994), "1994-01-02")
        self.assertEqual(day("1994-03-01/11", 1994), "1994-03-01")
        # A placeholder doesn't hide a real day later in the year.
        self.assertEqual(day("1990-01-01/11 1990-06-14/11", 1990), "1990-06-14")
        self.assertEqual(day("1990-12-31/11 1990-06-14/11", 1990), "1990-06-14")

    def test_release_day_after_an_earlier_month_is_not_the_first(self):
        day = wikidata.release_day
        self.assertEqual(day("1990-03-01/10 1990-06-14/11", 1990), "")
        self.assertEqual(day("1990-06-01/10 1990-06-14/11", 1990), "1990-06-14")
        self.assertEqual(day("1990-09-01/10 1990-06-14/11", 1990), "1990-06-14")
        # A month's last day stands for the month.
        self.assertEqual(day("1990-03-31/11 1990-06-14/11", 1990), "")
        self.assertEqual(day("1990-06-30/11 1990-06-14/11", 1990), "1990-06-14")
        # A year-only date says nothing about the month.
        self.assertEqual(day("1990-01-01/9 1990-06-14/11", 1990), "1990-06-14")

    def test_catalog_query_reads_best_rank_release_statements(self):
        q = wikidata.catalog_query(["Q172742"])
        self.assertIn("?st a wikibase:BestRank", q)

    def test_catalog_reads_the_games_a_preferred_platform_hides(self):
        # The Bugs Bunny Crazy Castle prefers the Famicom Disk System: wdt:P400 (best rank only)
        # hides its NES and Game Boy statements, ranked normal.
        def item(qid, **values):
            return {"item": {"value": f"http://www.wikidata.org/entity/{qid}"},
                    **{k: {"value": v} for k, v in values.items()}}

        class C:
            queries = []

            def json(self, url, params, retry=None):
                q = params["query"]
                C.queries.append(q)
                by_id = "VALUES ?item" in q
                if "?hidden" in q:
                    return {"results": {"bindings": [item("Q1"), item("Q3986143")]}}
                if "?places" in q:
                    return {"results": {"bindings": [item("Q3986143", places="Q17")] if by_id else []}}
                return {"results": {"bindings": [
                    item("Q3986143", label="The Bugs Bunny Crazy Castle", year="1989") if by_id
                    else item("Q1", label="Super Mario Bros.", year="1985")]}}
        cat = {x["qid"]: x for x in wikidata.catalog(C(), ["Q172742"])}
        self.assertEqual(sorted(cat), ["Q1", "Q3986143"])
        self.assertEqual(cat["Q3986143"]["names"], ["The Bugs Bunny Crazy Castle"])
        self.assertEqual(cat["Q3986143"]["places"], ["Q17"])
        self.assertEqual(len(C.queries), 5)
        hidden = C.queries[2]
        self.assertIn("wd:Q172742", hidden)
        self.assertIn("wikibase:NormalRank", hidden)
        self.assertIn("FILTER NOT EXISTS { ?item wdt:P400 ?platform }", hidden)
        # Q1 was read with the platform's games: only the hidden one is read again, by id.
        for q in C.queries[3:]:
            self.assertIn("VALUES ?item { wd:Q3986143 }", q)
            self.assertNotIn("wdt:P400", q)
        self.assertIn("wd:Q172742", C.queries[4])  # its releases on this system, or on none named

    def test_by_id_the_catalog_query_reads_only_those(self):
        q = wikidata.catalog_query(["Q172742"], ["Q3986143", "Q1 } DELETE {"])
        self.assertEqual(q.count("VALUES ?item { wd:Q3986143 }"), 2)  # and in its release days
        self.assertNotIn("wdt:P400", q)
        self.assertNotIn("DELETE", q)
        self.assertEqual(wikidata.catalog_query(["Q172742"], []), wikidata.catalog_query(["Q172742"]))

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
