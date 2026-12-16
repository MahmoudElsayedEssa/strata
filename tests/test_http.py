import unittest
from pathlib import Path

from strata import profile
from strata.http import DEFAULT_FAILED, HttpTracker, endpoint
from strata.redact import DEFAULT_HTTP_PATTERNS

RECORDED = Path(__file__).parent / "fixtures" / "device" / "xiaomi-25080RABDG-api37" / "http-lines-cold-start.txt"
HOST = "https://api.staging.example.test"
PATTERNS = dict(DEFAULT_HTTP_PATTERNS, failed=DEFAULT_FAILED)


def line(time, message, tid=100, pid=500, tag="okhttp.OkHttpClient"):
    return "%s %5d %5d I %s: %s" % (time, pid, tid, tag, message)


def request(time, method, path, tid=100):
    return line(time, "--> %s %s%s http/1.1" % (method, HOST, path), tid)


def response(time, status, path, ms=None, tid=100):
    tail = " (%dms)" % ms if ms is not None else ""
    return line(time, "<-- %d OK %s%s%s" % (status, HOST, path, tail), tid)


def run(lines, **kwargs):
    tracker = HttpTracker(PATTERNS, **kwargs)
    found = []
    for text in lines:
        found += tracker.feed(text)
    return found, tracker


def burst(count, step, path="/v1/items/%d", start=0):
    return [request("12-16 10:00:%06.3f" % (start + i * step), "GET", path % i if "%d" in path else path)
            for i in range(count)]


class HttpTest(unittest.TestCase):
    def test_endpoint_is_method_and_path_with_ids_replaced(self):
        self.assertEqual(endpoint("GET", "/v1/users/42/orders"), "GET /v1/users/{id}/orders")
        self.assertEqual(endpoint("get", "/files/9f86d081884c7d65/info"), "GET /files/{id}/info")
        self.assertEqual(endpoint("GET", "/o/3f2b8c1e-aaaa-4bbb-8ccc-1234567890ab"), "GET /o/{id}")
        self.assertEqual(endpoint("GET", "/a/b?page=2&sort=asc"), "GET /a/b?page&sort")
        self.assertEqual(endpoint("POST", "/a/b?"), "POST /a/b")
        self.assertEqual(endpoint("GET", "/rest/getHomePageCardsV2/cafe/v2"), "GET /rest/getHomePageCardsV2/cafe/v2")
        self.assertEqual(endpoint("GET", HOST + "/v1/a/7?x=1"), "GET /v1/a/{id}?x")
        self.assertEqual(endpoint("GET", ""), "GET /")

    def test_default_failed_is_the_one_the_profile_loader_uses(self):
        self.assertEqual(DEFAULT_FAILED, profile.DEFAULT_FAILED)

    def test_recorded_cold_start_gives_requests_and_latency(self):
        lines = RECORDED.read_text(encoding="utf-8").splitlines()
        found, tracker = run(lines)
        stats = tracker.stats()
        self.assertEqual(found, [])
        self.assertEqual(stats["requests"], 9)
        self.assertEqual(stats["timed"], 9)
        self.assertEqual(stats["errors"], 0)
        self.assertEqual(stats["latencyP50Ms"], 667)
        self.assertEqual(stats["latencyP90Ms"], 1413)
        self.assertIsNone(stats["latencyNote"])
        self.assertEqual(stats["slowest"][0],
                         {"endpoint": "GET /Saytar/rest/servicemanagement/getGenericConsumptionsV2", "p90Ms": 1413})
        self.assertEqual(stats["slowest"][1]["p90Ms"], 1151)
        self.assertEqual(stats["endpoints"]["POST /Saytar/rest/quickAccess/refreshSession"],
                         {"requests": 1, "errors": 0, "loops": 0})

    def test_4xx_and_5xx_are_errors_per_endpoint(self):
        lines = [
            request("12-16 10:00:01.000", "GET", "/v1/a", tid=1), response("12-16 10:00:01.100", 404, "/v1/a", 100, tid=1),
            request("12-16 10:00:02.000", "GET", "/v1/a", tid=1), response("12-16 10:00:02.100", 200, "/v1/a", 100, tid=1),
            request("12-16 10:00:03.000", "POST", "/v1/b/12", tid=2), response("12-16 10:00:03.100", 503, "/v1/b/12", 80, tid=2),
            request("12-16 10:00:04.000", "GET", "/v1/c", tid=3), response("12-16 10:00:04.100", 399, "/v1/c", 5, tid=3),
            request("12-16 10:00:05.000", "GET", "/v1/c", tid=3), response("12-16 10:00:05.100", 400, "/v1/c", 5, tid=3),
        ]
        found, tracker = run(lines)
        self.assertEqual([(d.kind, d.signature) for d in found], [
            ("http-error", "GET /v1/a 404"), ("http-error", "POST /v1/b/{id} 503"), ("http-error", "GET /v1/c 400")])
        self.assertEqual(found[0].time, "12-16 10:00:01.100")
        self.assertEqual(found[0].pid, 500)
        self.assertEqual(found[0].frame, "GET /v1/a")
        self.assertFalse(found[0].approximate)
        stats = tracker.stats()
        self.assertEqual(stats["errors"], 3)
        self.assertEqual(stats["endpoints"]["GET /v1/a"], {"requests": 2, "errors": 1, "loops": 0})
        self.assertEqual(stats["endpoints"]["POST /v1/b/{id}"]["errors"], 1)

    def test_failed_call_is_paired_with_the_request_on_the_same_thread(self):
        lines = [
            request("12-16 10:00:01.000", "POST", "/v1/pay", tid=7),
            request("12-16 10:00:01.050", "GET", "/v1/other", tid=8),
            line("12-16 10:00:01.900", "<-- HTTP FAILED: java.net.SocketTimeoutException: timeout", tid=7),
        ]
        found, tracker = run(lines)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kind, "http-error")
        self.assertEqual(found[0].signature, "POST /v1/pay failed")
        self.assertIn("SocketTimeoutException", found[0].detail)
        self.assertEqual(tracker.stats()["errors"], 1)
        self.assertEqual(tracker.stats()["endpoints"]["POST /v1/pay"]["errors"], 1)
        self.assertEqual(tracker.stats()["endpoints"]["GET /v1/other"]["errors"], 0)
        # the request is used up: a second failed line on that thread has nothing to pair with
        again = tracker.feed(line("12-16 10:00:02.000", "<-- HTTP FAILED: java.io.IOException: gone", tid=7))
        self.assertEqual(again[0].signature, "unknown failed")

    def test_same_endpoint_more_than_8_times_in_10_seconds_is_a_loop(self):
        found, tracker = run(burst(9, 1.0))
        loops = [d for d in found if d.kind == "http-loop"]
        self.assertEqual(len(loops), 1)
        self.assertEqual(loops[0].signature, "GET /v1/items/{id}")
        self.assertEqual(loops[0].time, "12-16 10:00:00.000")
        self.assertIn("9", loops[0].detail)
        self.assertEqual(tracker.stats()["endpoints"]["GET /v1/items/{id}"]["loops"], 1)
        self.assertEqual(tracker.stats()["loops"], 1)
        self.assertEqual(run(burst(8, 1.0))[0], [])
        self.assertEqual(run(burst(9, 1.5))[0], [])  # 9 requests over 12 s
        self.assertEqual(len(run(burst(9, 1.25))[0]), 1)  # exactly 10 s still counts
        found, _ = run(burst(30, 0.2))
        self.assertEqual(len(found), 1)  # one report for one loop, not one per extra request
        found, _ = run(burst(5, 1.0), loop_count=4, loop_seconds=5)
        self.assertEqual(len(found), 1)

    def test_a_loop_that_ends_and_starts_again_is_reported_again(self):
        first = burst(9, 0.5, start=0)
        second = burst(9, 0.5, start=30)
        found, tracker = run(first + second)
        self.assertEqual(len(found), 2)
        self.assertEqual(tracker.stats()["loops"], 2)

    def test_loop_count_crosses_midnight_of_new_year(self):
        lines = [request("12-31 23:59:%02d.000" % (55 + i), "GET", "/v1/x") for i in range(5)]
        lines += [request("01-01 00:00:%02d.000" % i, "GET", "/v1/x") for i in range(4)]
        found, _ = run(lines)
        self.assertEqual(len(found), 1)

    def test_lines_belong_to_a_test_by_device_time(self):
        lines = [
            request("12-16 10:00:00.000", "GET", "/v1/before"),
            request("12-16 10:00:10.000", "GET", "/v1/in"),
            response("12-16 10:00:10.200", 500, "/v1/in", 200),
            request("12-16 10:00:20.000", "GET", "/v1/after"),
        ]
        found, tracker = run(lines, start="12-16 10:00:05.000", end="12-16 10:00:15.000")
        self.assertEqual([d.signature for d in found], ["GET /v1/in 500"])
        self.assertEqual(tracker.stats()["requests"], 1)
        self.assertEqual(list(tracker.stats()["endpoints"]), ["GET /v1/in"])
        _, other = run(lines, start="12-16 10:00:15.000")
        self.assertEqual(list(other.stats()["endpoints"]), ["GET /v1/after"])
        _, both = run(lines)
        self.assertEqual(both.stats()["requests"], 3)

    def test_latency_not_available_without_durations(self):
        lines = [request("12-16 10:00:01.000", "GET", "/v1/a"), response("12-16 10:00:01.100", 200, "/v1/a")]
        _, tracker = run(lines)
        stats = tracker.stats()
        self.assertEqual(stats["requests"], 1)
        self.assertIsNone(stats["latencyP50Ms"])
        self.assertIsNone(stats["latencyP90Ms"])
        self.assertEqual(stats["slowest"], [])
        self.assertIn("latency not available", stats["latencyNote"])
        empty = HttpTracker(PATTERNS).stats()
        self.assertEqual(empty["requests"], 0)
        self.assertIsNone(empty["latencyP50Ms"])
        self.assertIn("latency not available", empty["latencyNote"])

    def test_profile_patterns_are_used(self):
        patterns = {
            "request": r"^REQ (?P<method>[A-Z]+) (?P<url>\S+)",
            "response": r"^RES (?P<status>\d{3}) (?P<url>\S+) in (?P<ms>\d+)ms",
            "failed": r"^FAIL (?P<error>.+)$",
        }
        tracker = HttpTracker(patterns)
        out = []
        for text in [
            line("12-16 10:00:01.000", "REQ GET https://h.example.test/v1/a/5"),
            line("12-16 10:00:01.200", "RES 500 https://h.example.test/v1/a/5 in 200ms"),
            line("12-16 10:00:02.000", "REQ POST https://h.example.test/v1/b"),
            line("12-16 10:00:02.500", "FAIL java.io.IOException: reset"),
            request("12-16 10:00:03.000", "GET", "/v1/default-format"),
        ]:
            out += tracker.feed(text)
        self.assertEqual([d.signature for d in out], ["GET /v1/a/{id} 500", "POST /v1/b failed"])
        self.assertEqual(tracker.stats()["requests"], 2)
        self.assertEqual(tracker.stats()["latencyP50Ms"], 200)

    def test_a_missing_failed_pattern_falls_back_to_the_default(self):
        tracker = HttpTracker(dict(DEFAULT_HTTP_PATTERNS))
        tracker.feed(request("12-16 10:00:01.000", "GET", "/v1/a"))
        found = tracker.feed(line("12-16 10:00:01.500", "<-- HTTP FAILED: java.io.IOException: x"))
        self.assertEqual(found[0].signature, "GET /v1/a failed")

    def test_other_text_is_ignored(self):
        _, tracker = run(["", "not a log line", line("12-16 10:00:01.000", "hello"),
                          "--------- beginning of main"])
        self.assertEqual(tracker.stats()["requests"], 0)

    def test_stack_and_detail_hold_no_query_values(self):
        tracker = HttpTracker(PATTERNS)
        tracker.feed(line("12-16 10:00:01.000", "--> GET %s/v1/a?code=SECRETVALUE http/1.1" % HOST))
        found = tracker.feed(line("12-16 10:00:01.100", "<-- 500 Err %s/v1/a?code=SECRETVALUE (90ms)" % HOST))
        self.assertEqual(len(found), 1)
        text = " ".join(found[0].stack + [found[0].detail, found[0].frame, found[0].signature])
        self.assertNotIn("SECRETVALUE", text)
        self.assertEqual(found[0].signature, "GET /v1/a?code 500")


if __name__ == "__main__":
    unittest.main()
