import base64
import random
import string
import unittest
import urllib.parse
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


class CancelledTest(unittest.TestCase):
    def test_a_cancelled_call_is_counted_not_an_error(self):
        found, tracker = run([request("12-16 10:00:01.000", "GET", "/v1/a", tid=7),
                              line("12-16 10:00:01.100", "<-- HTTP FAILED: java.io.IOException: Canceled", tid=7)])
        stats = tracker.stats()
        self.assertEqual(found, [])
        self.assertEqual(stats["errors"], 0)
        self.assertEqual(stats["cancelled"], 1)
        self.assertEqual(stats["endpoints"]["GET /v1/a"]["cancelled"], 1)
        self.assertEqual(stats["endpoints"]["GET /v1/a"]["errors"], 0)

    def test_other_failures_stay_errors(self):
        for error in ("java.net.SocketException: Socket closed", "java.net.UnknownHostException: no host"):
            found, tracker = run([request("12-16 10:00:01.000", "GET", "/v1/a", tid=7),
                                  line("12-16 10:00:01.100", "<-- HTTP FAILED: " + error, tid=7)])
            self.assertEqual([d.kind for d in found], ["http-error"])
            self.assertEqual(tracker.stats()["errors"], 1)
            self.assertEqual(tracker.stats()["cancelled"], 0)

    def test_a_cancelled_call_with_no_known_request_is_counted(self):
        found, tracker = run([line("12-16 10:00:01.100", "<-- HTTP FAILED: java.io.IOException: Canceled", tid=7)])
        self.assertEqual(found, [])
        self.assertEqual(tracker.stats()["cancelled"], 1)
        self.assertEqual(tracker.stats()["errors"], 0)


class KilledByStressTest(unittest.TestCase):
    FAILED = "<-- HTTP FAILED: java.net.SocketException: Socket closed"

    def feed(self, killed):
        tracker = HttpTracker(PATTERNS)
        tracker.killed_by_stress = killed
        found = []
        for text in (request("12-16 10:00:01.000", "GET", "/v1/a", tid=7), line("12-16 10:00:01.100", self.FAILED, tid=7)):
            found += tracker.feed(text)
        return found, tracker.stats()

    def test_socket_closed_right_after_a_killing_stressor_is_counted_not_an_error(self):
        found, stats = self.feed(True)
        self.assertEqual(found, [])
        self.assertEqual((stats["errors"], stats["cancelled"], stats["killedByStress"]), (0, 0, 1))
        self.assertEqual(stats["endpoints"]["GET /v1/a"]["killedByStress"], 1)
        self.assertEqual(stats["endpoints"]["GET /v1/a"]["errors"], 0)

    def test_socket_closed_in_any_other_situation_stays_a_finding(self):
        found, stats = self.feed(False)
        self.assertEqual([d.kind for d in found], ["http-error"])
        self.assertEqual((stats["errors"], stats["killedByStress"]), (1, 0))

    def test_another_failure_after_a_kill_stays_a_finding(self):
        tracker = HttpTracker(PATTERNS)
        tracker.killed_by_stress = True
        found = tracker.feed(line("12-16 10:00:01.100", "<-- HTTP FAILED: java.net.UnknownHostException: no host", tid=7))
        self.assertEqual([d.kind for d in found], ["http-error"])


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

    def test_a_version_like_segment_becomes_an_id(self):
        self.assertEqual(endpoint("GET", "/v1.20.300/items"), "GET /{id}/items")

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
                         {"requests": 1, "errors": 0, "loops": 0, "cancelled": 0, "killedByStress": 0})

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
        self.assertEqual(stats["endpoints"]["GET /v1/a"], {"requests": 2, "errors": 1, "loops": 0, "cancelled": 0, "killedByStress": 0})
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

    def test_personal_data_and_tokens_in_path_segments_are_not_kept(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r"
        cases = [
            ("/v1/users/john.doe@example.com/profile", "john.doe", "GET /v1/users/{id}/profile"),
            ("/u/john%40example.com", "john", "GET /u/{id}"),
            ("/u/JOHN%40EXAMPLE.COM", "JOHN", "GET /u/{id}"),
            ("/msisdn/+201012345678/bill", "201012345678", "GET /msisdn/{id}/bill"),
            ("/v1/a;jsessionid=ABCDEF0123456789XYZ", "ABCDEF0123456789XYZ", "GET /v1/a"),
            ("/v1/a;jsessionid=ABCDEF0123456789XYZ/list", "ABCDEF0123456789XYZ", "GET /v1/a/list"),
            ("/reset/" + jwt, "eyJ", "GET /reset/{id}"),
            ("/session/Zx81QwErTy93LkJhGf52", "Zx81QwErTy93LkJhGf52", "GET /session/{id}"),
            ("/t/" + "YWJjZGVmZ2hp" + "amtsbW5vcHFy" + "==", "YWJj", "GET /t/{id}"),
            ("/t/aGVsbG8gd29ybGQ1Mw%3D%3D", "aGVs", "GET /t/{id}"),
            ("/u/+971-50-123-4567", "123-4567", "GET /u/{id}"),
            ("/u/%2B971501234567", "971501234567", "GET /u/{id}"),
            ("/u/4111-1111-1111-1111", "4111", "GET /u/{id}"),
            ("/u/john.doe%2540x.com", "john", "GET /u/{id}"),
            ("/u/abcdefghijklmnopqrstuvwx", "abcdefgh", "GET /u/{id}"),
            ("/t/ya29." + "a0AfH6SMBxQkz7Lr9TqWvYpN3eHjK2", "a0AfH6", "GET /t/{id}"),
            ("/t/Ab3dEfGh1J" + "." + "kLmN0pQrS2t", "kLmN0", "GET /t/{id}"),
        ]
        for path, secret, expected in cases:
            with self.subTest(path=path):
                tracker = HttpTracker(PATTERNS)
                tracker.feed(request("12-16 10:00:01.000", "GET", path))
                found = tracker.feed(response("12-16 10:00:01.100", 500, path, 50))
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0].signature, expected + " 500")
                text = " ".join(found[0].stack + [found[0].detail, found[0].frame, found[0].signature])
                text += " " + " ".join(tracker.stats()["endpoints"]) + " " + str(tracker.stats()["slowest"])
                self.assertNotIn(secret, text)
        self.assertEqual(endpoint("GET", "/a/me@example.com"), "GET /a/{id}")
        self.assertEqual(endpoint("GET", "/v1.2.3/items"), "GET /v1.2.3/items")

    def test_many_distinct_endpoints_are_counted_under_other(self):
        lines = []
        for i in range(500):
            lines.append(request("12-16 10:%02d:%02d.000" % (i // 60, i % 60), "GET", "/search/q%dx" % i))
            lines.append(response("12-16 10:%02d:%02d.100" % (i // 60, i % 60), 500 if i % 2 else 200, "/search/q%dx" % i, 10))
        found, tracker = run(lines)
        stats = tracker.stats()
        self.assertEqual(stats["requests"], 500)
        self.assertEqual(stats["errors"], 250)
        self.assertLessEqual(len(stats["endpoints"]), 201)
        self.assertEqual(stats["endpoints"]["other"]["requests"], 300)
        self.assertEqual(sum(v["requests"] for v in stats["endpoints"].values()), 500)
        self.assertLessEqual(len(tracker._windows), 201)
        self.assertLessEqual(len(tracker._durations), 201)
        self.assertEqual(stats["timed"], 500)
        self.assertIn("other", stats["endpointsNote"])
        self.assertIsNone(HttpTracker(PATTERNS).stats()["endpointsNote"])

    def test_a_duration_that_is_not_an_ascii_number_does_not_raise(self):
        patterns = dict(PATTERNS, response=r"^<-- (?P<status>\d{3}) (?P<url>\S+) (?P<ms>\S+)$")
        tracker = HttpTracker(patterns)
        stacks = []
        for index, ms in enumerate(["\u00b2", "abc", "-5", "12"]):
            tracker.feed(request("12-16 10:00:0%d.000" % index, "GET", "/v1/a"))
            found = tracker.feed(line("12-16 10:00:0%d.100" % index, "<-- 500 %s/v1/a %s" % (HOST, ms)))
            self.assertEqual(len(found), 1)
            stacks.append(" ".join(found[0].stack))
        for bad in ("(abcms)", "(-5ms)", "(\u00b2ms)"):
            self.assertNotIn(bad, " ".join(stacks))
        self.assertIn("(12ms)", stacks[-1])
        stats = tracker.stats()
        self.assertEqual(stats["timed"], 1)
        self.assertEqual(stats["errors"], 4)
        self.assertEqual(stats["latencyP50Ms"], 12)

    def test_a_response_without_a_request_uses_the_one_entry_with_that_path(self):
        lines = [request("12-16 10:00:01.000", "GET", "/v1/a"), response("12-16 10:00:01.100", 200, "/v1/a"),
                 response("12-16 10:00:02.000", 500, "/v1/a")]
        found, tracker = run(lines)
        self.assertEqual(found[0].signature, "GET /v1/a 500")
        self.assertEqual(list(tracker.stats()["endpoints"]), ["GET /v1/a"])
        self.assertEqual(tracker.stats()["endpoints"]["GET /v1/a"], {"requests": 1, "errors": 1, "loops": 0, "cancelled": 0, "killedByStress": 0})
        # two entries with that path (two methods): the method stays unknown
        lines = [request("12-16 10:00:01.000", "GET", "/v1/a"), response("12-16 10:00:01.100", 200, "/v1/a"),
                 request("12-16 10:00:01.500", "POST", "/v1/a", tid=2), response("12-16 10:00:01.600", 200, "/v1/a", tid=2),
                 response("12-16 10:00:02.000", 500, "/v1/a", tid=3)]
        found, tracker = run(lines)
        self.assertEqual(found[0].signature, "? /v1/a 500")

    def test_recorded_and_common_names_stay_readable(self):
        names = ("Saytar rest servicemanagement downloadAndGet availableOfferV2 getGenericConsumptionsV2 "
                 "getHomePageCardsV2 dailyTipsWS dailyTipsExtraGift quickAccess refreshSession getDigitalProduct "
                 "getAddresses getURLForUser XMLHttpRequest user-profile-settings get_user_details2 "
                 "notificationsettings checkoutpaymentmethods getHomePageCardsV12 OAuth2Callback q12x en-US "
                 "v1.2.3 1.0 getUserProfile.json profile-picture.png").split()
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(endpoint("GET", "/a/" + name), "GET /a/" + name)

    def test_padded_and_encoded_tokens_become_id(self):
        raw = "YWJjZGVmZ2hp" + "amtsbW5vcHFy"
        for text in (raw, raw + "==", raw + "%3D%3D", raw + "%3d%3d", "aGVsbG8gd29ybGQ1Mw%3D%3D",
                     "YWJjZGVm+Z2hpamtsbW5v", "YWJjZGVm%2BZ2hpamtsbW5v"):
            with self.subTest(text=text):
                self.assertEqual(endpoint("GET", "/t/" + text), "GET /t/{id}")
        self.assertEqual(endpoint("GET", "/auth/Bearer%20abcDEFghiJKLmnoPQRstu1"), "GET /auth/{id}")
        rng = random.Random(16)
        for count in (12, 16, 24):
            for _ in range(50):
                data = bytes(rng.randrange(256) for _ in range(count))
                text = urllib.parse.quote(base64.b64encode(data).decode(), safe="")
                self.assertEqual(endpoint("GET", "/t/" + text), "GET /t/{id}", text)

    def test_random_tokens_with_few_digits_become_id(self):
        rng = random.Random(6)
        alpha = string.ascii_letters + "-_"
        for length in (16, 22, 32):
            for digits in range(4):
                for _ in range(25):
                    chars = [rng.choice(alpha) for _ in range(length - digits)]
                    for _ in range(digits):
                        chars.insert(rng.randrange(len(chars) + 1), rng.choice(string.digits))
                    text = "".join(chars)
                    self.assertEqual(endpoint("GET", "/reset/" + text), "GET /reset/{id}", text)
        self.assertEqual(endpoint("GET", "/reset/abcdefghijklmnopqrstuvwx"), "GET /reset/{id}")
        # accepted false redaction: a real name that looks like a token is hidden too
        self.assertEqual(endpoint("GET", "/reset/getUserByIdAndType"), "GET /reset/{id}")

    def test_separated_phone_card_and_id_numbers_become_id(self):
        for text in ("+971-50-123-4567", "%2B971501234567", "+971%2050%20123%204567", "4111-1111-1111-1111",
                     "784-1990-1234567-1", "1990-01-15", "sid=AbCd1234",
                     "\u0664\u0661\u0661\u0661-\u0661\u0661\u0661\u0661-\u0661\u0661\u0661\u0661-\u0661\u0661\u0661\u0661"):
            with self.subTest(text=text):
                self.assertEqual(endpoint("GET", "/u/" + text), "GET /u/{id}")
        self.assertEqual(endpoint("GET", "/api/1.0/x"), "GET /api/1.0/x")

    def test_double_encoded_email_becomes_id(self):
        for text in ("john.doe%2540x.com", "john%252540x.com", "john%25252540x.com"):
            with self.subTest(text=text):
                self.assertEqual(endpoint("GET", "/u/" + text), "GET /u/{id}")

    def test_query_parameter_names_that_look_like_data_become_id(self):
        self.assertEqual(endpoint("GET", "/a?john@x.test=1&page=2"), "GET /a?{id}&page")
        self.assertEqual(endpoint("GET", "/a?john%40x.test=1"), "GET /a?{id}")
        self.assertEqual(endpoint("GET", "/a?x@y.test=1&p@q.test=2"), "GET /a?{id}")
        self.assertEqual(endpoint("GET", "/a?a=1&b=2"), "GET /a?a&b")

    def test_stack_shows_the_parsed_duration(self):
        patterns = dict(PATTERNS, response=r"^<-- (?P<status>\d{3}) (?P<url>\S+) \[(?P<ms>[^\]]*)\]$")
        for ms, shown in ((" 12 ", "(12ms)"), ("1_000", "(1000ms)"), ("\u0664\u0662", "(42ms)")):
            with self.subTest(ms=ms):
                tracker = HttpTracker(patterns)
                tracker.feed(request("12-16 10:00:01.000", "GET", "/v1/a"))
                found = tracker.feed(line("12-16 10:00:01.100", "<-- 500 %s/v1/a [%s]" % (HOST, ms)))
                self.assertEqual(len(found), 1)
                self.assertTrue(found[0].stack[-1].endswith(shown), found[0].stack)

    def test_a_guess_ignores_earlier_orphan_entries(self):
        lines = [response("12-16 10:00:00.500", 500, "/v1/a", tid=2),
                 request("12-16 10:00:01.000", "GET", "/v1/a"), response("12-16 10:00:01.100", 200, "/v1/a"),
                 response("12-16 10:00:02.000", 500, "/v1/a", tid=3)]
        found, _ = run(lines)
        self.assertEqual([d.signature for d in found], ["? /v1/a 500", "GET /v1/a 500"])

    def test_tokens_with_dots_and_tildes_become_id(self):
        for text in ("ya29." + "a0AfH6SMBxQkz7Lr9TqWvYpN3eHjK2", "Fe26." + "2abcDEFghiJKLmnoPQR",
                     "sess." + "AbCdEfGhIjKlMnOpQr", "Ab3dEfGh1J" + "." + "kLmN0pQrS2t"):
            with self.subTest(text=text):
                self.assertEqual(endpoint("GET", "/t/" + text), "GET /t/{id}")
        an = string.ascii_letters + string.digits
        rng = random.Random(10)
        for _ in range(200):
            text = "".join(rng.choice(an) for _ in range(10)) + "." + "".join(rng.choice(an) for _ in range(11))
            self.assertEqual(endpoint("GET", "/t/" + text), "GET /t/{id}", text)
        rng = random.Random(29)
        alpha = string.ascii_letters + string.digits + ".~_-"
        for length in (16, 22, 32):
            for _ in range(100):
                text = "".join(rng.choice(alpha) for _ in range(length))
                self.assertEqual(endpoint("GET", "/t/" + text), "GET /t/{id}", text)

    def test_ids_with_a_short_letter_prefix_become_id(self):
        for text in ("ORD-2024-000123", "INV2021034059", "user_12345678", "cust-00012345"):
            with self.subTest(text=text):
                self.assertEqual(endpoint("GET", "/orders/" + text), "GET /orders/{id}")
        found, tracker = run(burst(9, 1.0, "/orders/ORD-2024-00010%d"))
        self.assertEqual([d.kind for d in found], ["http-loop"])
        self.assertEqual(list(tracker.stats()["endpoints"]), ["GET /orders/{id}"])


if __name__ == "__main__":
    unittest.main()
