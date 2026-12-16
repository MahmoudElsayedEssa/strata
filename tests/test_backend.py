import unittest
from pathlib import Path

from strata import redact
from strata.backend import Backend, BackendWatch, call_host, classify
from strata.profile import load_profile

FIXTURES = Path(__file__).parent / "fixtures" / "device" / "xiaomi-25080RABDG-api37"

# The MyEtisalat patterns live here until the profile file exists (step 4).
PROFILE = {
    "hosts": {
        "production": ["etisalat.com.eg"],
        "test": ["api.staging.example.test"],
        "neutral": ["twistmena.com"],
    },
    "http_patterns": {
        "request": r"--> (?P<method>[A-Z]+) (?P<url>https?://\S+)",
        "response": r"<-- (?P<status>\d{3})\b.*?(?P<url>https?://\S+?)(?: \((?P<ms>\d+)ms\))?$",
    },
}

PREFIX = "12-16 17:08:48.691 23414 23644 I okhttp.OkHttpClient: "


def request(url, method="GET"):
    return "%s--> %s %s http/1.1" % (PREFIX, method, url)


def response(url, status="200 OK", ms=120):
    return "%s<-- %s %s (%dms)" % (PREFIX, status, url, ms)


TEST_CALL = request("https://api.staging.example.test/v1/profile")
NEUTRAL_CALL = request("https://api.twistmena.com/music/tracks")
PROD_CALL = request("https://mab.etisalat.com.eg:11003/Saytar/rest/account/profile?<query>")
UNLISTED_CALL = request("https://tracker.unlisted.example.test/collect")


class ClassifyTest(unittest.TestCase):
    def test_recorded_cold_start_is_production(self):
        lines = (FIXTURES / "http-lines-cold-start.txt").read_text(encoding="utf-8").splitlines()
        backend = classify(lines, PROFILE)
        self.assertIsInstance(backend, Backend)
        self.assertEqual(backend.cls, "production")
        self.assertEqual(backend.hosts_by_kind["production"], ["mab.etisalat.com.eg"])
        self.assertEqual(backend.hosts_by_kind["neutral"], ["api.twistmena.com"])
        self.assertIn(("mab.etisalat.com.eg", "production"), backend.evidence)
        self.assertIn(("api.twistmena.com", "neutral"), backend.evidence)

    def test_any_production_host_wins_over_test_hosts(self):
        self.assertEqual(classify([TEST_CALL, PROD_CALL], PROFILE).cls, "production")
        self.assertEqual(classify([PROD_CALL, TEST_CALL, UNLISTED_CALL], PROFILE).cls, "production")

    def test_test_needs_a_test_host_and_nothing_unlisted(self):
        backend = classify([TEST_CALL, NEUTRAL_CALL], PROFILE)
        self.assertEqual(backend.cls, "test")
        self.assertEqual(backend.hosts_by_kind["test"], ["api.staging.example.test"])

    def test_unlisted_host_makes_it_unknown(self):
        backend = classify([TEST_CALL, UNLISTED_CALL], PROFILE)
        self.assertEqual(backend.cls, "unknown")
        self.assertEqual(backend.hosts_by_kind["unlisted"], ["tracker.unlisted.example.test"])
        self.assertIn(("tracker.unlisted.example.test", "unlisted"), backend.evidence)

    def test_missing_profile_is_unknown_not_an_error(self):
        self.assertEqual(classify([TEST_CALL], None).cls, "unknown")
        self.assertEqual(classify([TEST_CALL], {}).cls, "unknown")
        watch = BackendWatch(classify([], None), None)
        self.assertIsNone(watch.see(PROD_CALL))

    def test_no_calls_is_unknown(self):
        self.assertEqual(classify([], PROFILE).cls, "unknown")

    def test_only_neutral_calls_is_unknown(self):
        self.assertEqual(classify([NEUTRAL_CALL], PROFILE).cls, "unknown")

    def test_host_matches_subdomains_and_ignores_port(self):
        backend = classify([request("https://mab.etisalat.com.eg:11003/x")], PROFILE)
        self.assertEqual(backend.cls, "production")
        self.assertEqual(backend.hosts_by_kind["production"], ["mab.etisalat.com.eg"])
        self.assertEqual(classify([request("https://etisalat.com.eg/x")], PROFILE).cls, "production")
        evil = classify([request("https://etisalat.com.eg.evil.test/x")], PROFILE)
        self.assertEqual(evil.cls, "unknown")
        self.assertEqual(evil.hosts_by_kind["unlisted"], ["etisalat.com.eg.evil.test"])
        lookalike = classify([request("https://notetisalat.com.eg/x")], PROFILE)
        self.assertEqual(lookalike.hosts_by_kind["production"], [])

    def test_lines_not_matching_the_patterns_are_ignored(self):
        lines = [
            PREFIX + "Authorization: Bearer abc",
            PREFIX + "Referer: https://etisalat.com.eg/home",
            PREFIX + '{"redirect":"https://etisalat.com.eg/x"}',
            "some other tag: --> not a call",
        ]
        backend = classify(lines + [TEST_CALL], PROFILE)
        self.assertEqual(backend.cls, "test")
        self.assertEqual(backend.hosts_by_kind["production"], [])
        self.assertEqual(backend.evidence, [("api.staging.example.test", "test")])

    def test_responses_count_as_evidence_too(self):
        backend = classify([response("https://mab.etisalat.com.eg:11003/a")], PROFILE)
        self.assertEqual(backend.cls, "production")

    def test_note_says_calls_outside_the_logged_client_are_not_seen(self):
        note = classify([TEST_CALL], PROFILE).note
        for word in ("web view", "Flutter", "image"):
            self.assertIn(word, note)
        self.assertIn("not seen", note)


class WatchTest(unittest.TestCase):
    def test_watch_stops_input_when_production_or_unlisted_host_appears_under_test(self):
        for bad in (PROD_CALL, UNLISTED_CALL):
            backend = classify([TEST_CALL], PROFILE)
            watch = BackendWatch(backend, PROFILE)
            self.assertEqual(watch.cls, "test")
            self.assertIsNone(watch.see(TEST_CALL))
            self.assertIsNone(watch.see(NEUTRAL_CALL))
            self.assertEqual(watch.see(bad), "stop")
            self.assertEqual(watch.cls, "production")
            self.assertIsNone(watch.see(TEST_CALL))
            self.assertEqual(watch.cls, "production")

    def test_watch_changes_nothing_under_production_rules(self):
        for cls, lines in (("production", [PROD_CALL]), ("unknown", [])):
            watch = BackendWatch(classify(lines, PROFILE), PROFILE)
            self.assertEqual(watch.cls, cls)
            for line in (TEST_CALL, UNLISTED_CALL, PROD_CALL, NEUTRAL_CALL):
                self.assertIsNone(watch.see(line))
            self.assertEqual(watch.cls, cls)

    def test_watch_never_treats_unknown_as_test(self):
        watch = BackendWatch(classify([], PROFILE), PROFILE)
        watch.see(TEST_CALL)
        self.assertEqual(watch.cls, "unknown")


class LoadedProfileTest(unittest.TestCase):
    """A loaded profile has `^`-anchored default patterns that expect the message part."""

    @classmethod
    def setUpClass(cls):
        cls.profile = load_profile("myetisalat")

    def test_real_threadtime_line_gives_the_host(self):
        lines = (FIXTURES / "http-lines-cold-start.txt").read_text(encoding="utf-8").splitlines()
        hosts = [call_host(line, self.profile) for line in lines]
        self.assertIn("mab.etisalat.com.eg", hosts)

    def test_bare_message_gives_the_host(self):
        self.assertEqual(call_host("--> GET https://mab.etisalat.com.eg:11003/x http/1.1", self.profile),
                         "mab.etisalat.com.eg")
        self.assertEqual(call_host("<-- 200 OK https://mab.etisalat.com.eg/x (12ms)", self.profile),
                         "mab.etisalat.com.eg")

    def test_a_line_matching_no_pattern_gives_none(self):
        self.assertIsNone(call_host(PREFIX + "just a message about https://mab.etisalat.com.eg/", self.profile))
        self.assertIsNone(call_host("not a log line", self.profile))
        self.assertIsNone(call_host("", self.profile))

    def test_production_and_staging_through_classify_and_watch(self):
        prod = request("https://mab.etisalat.com.eg:11003/Saytar/rest/account/profile")
        staging = request("https://api.staging.example.test/v1/profile")
        profile = dict(self.profile, hosts={"production": ["etisalat.com.eg"], "test": ["staging.example.test"]})
        self.assertEqual(classify([prod], profile).cls, "production")
        self.assertEqual(classify([staging], profile).cls, "test")
        watch = BackendWatch(classify([staging], profile), profile)
        self.assertEqual(watch.cls, "test")
        self.assertIsNone(watch.see(staging))
        self.assertEqual(watch.see(prod), "stop")
        self.assertEqual(watch.cls, "production")
        self.assertEqual(watch.trigger, ("mab.etisalat.com.eg", "production"))

    def test_an_unanchored_override_still_works(self):
        profile = dict(self.profile, http_patterns={
            "request": r"--> (?P<method>[A-Z]+) (?P<url>https?://\S+)",
            "response": r"<-- (?P<status>\d{3})\b.*?(?P<url>https?://\S+?)(?: \((?P<ms>\d+)ms\))?$",
        })
        self.assertEqual(call_host(PROD_CALL, profile), "mab.etisalat.com.eg")
        self.assertEqual(call_host("--> GET https://a.example.test/ http/1.1", profile), "a.example.test")
        self.assertIsNone(call_host(PREFIX + "nothing here", profile))

ANALYTICS = "12-16 17:08:50.207 23414 23665 D Analytics: "


class HttpTagTest(unittest.TestCase):
    """Only the app's HTTP client tags count as calls; any other tag naming a host is not a call."""

    @classmethod
    def setUpClass(cls):
        cls.profile = dict(load_profile("myetisalat"))
        cls.profile["hosts"] = {"production": ["etisalat.com.eg"], "test": ["stg.etisalat.eg"]}

    def test_a_non_http_tag_naming_a_test_host_is_not_a_call(self):
        self.assertIsNone(call_host(ANALYTICS + "--> GET https://stg.etisalat.eg/track", self.profile))
        self.assertIsNone(call_host(ANALYTICS + "<-- 200 OK https://stg.etisalat.eg/track (5ms)", self.profile))

    def test_an_http_tag_still_gives_the_host(self):
        line = "12-16 17:08:50.207 23414 23665 D okhttp.OkHttpClient: --> GET https://stg.etisalat.eg/track"
        self.assertEqual(call_host(line, self.profile), "stg.etisalat.eg")

    def test_a_profile_can_name_its_own_http_tags(self):
        line = ANALYTICS + "--> GET https://stg.etisalat.eg/track"
        profile = dict(self.profile, http_tags=["analytics"])
        self.assertEqual(call_host(line, profile), "stg.etisalat.eg")

    def test_an_unanchored_pattern_does_not_skip_the_tag_check(self):
        profile = dict(self.profile, http_patterns={"request": r"--> (?P<method>[A-Z]+) (?P<url>https?://\S+)"})
        self.assertIsNone(call_host(ANALYTICS + "--> GET https://stg.etisalat.eg/track", profile))

    def test_production_wins_through_threadtime_lines(self):
        staging = request("https://stg.etisalat.eg/v1/profile")
        prod = request("https://mab.etisalat.com.eg/Saytar/rest/x")
        self.assertEqual(classify([staging, prod], self.profile).cls, "production")

    def test_staging_with_an_unlisted_host_is_unknown(self):
        staging = request("https://stg.etisalat.eg/v1/profile")
        other = request("https://tracker.unlisted.example.test/collect")
        self.assertEqual(classify([staging, other], self.profile).cls, "unknown")

    def test_a_staging_line_from_a_non_http_tag_only_is_unknown_not_test(self):
        backend = classify([ANALYTICS + "--> GET https://stg.etisalat.eg/track"], self.profile)
        self.assertEqual(backend.cls, "unknown")
        self.assertEqual(backend.evidence, [])

    def test_the_watch_stops_on_a_production_host_from_any_tag(self):
        staging = request("https://stg.etisalat.eg/v1/profile")
        for tag in ("Analytics", "Network", "ApiClient", "System.out"):
            with self.subTest(tag=tag):
                watch = BackendWatch(classify([staging], self.profile), self.profile)
                line = "12-16 17:08:50.207 23414 23665 D %s: --> GET https://mab.etisalat.com.eg/x" % tag
                self.assertEqual(watch.see(line), "stop")
                self.assertEqual(watch.cls, "production")

    def test_the_watch_stops_on_an_unlisted_host_from_any_tag(self):
        watch = BackendWatch(classify([request("https://stg.etisalat.eg/a")], self.profile), self.profile)
        self.assertEqual(watch.see(ANALYTICS + "--> GET https://tracker.unlisted.example.test/c"), "stop")

    def test_the_watch_ignores_a_test_host_from_a_non_http_tag(self):
        watch = BackendWatch(classify([request("https://stg.etisalat.eg/a")], self.profile), self.profile)
        self.assertIsNone(watch.see(ANALYTICS + "--> GET https://stg.etisalat.eg/track"))
        self.assertEqual(watch.cls, "test")

    def test_a_production_host_from_a_non_http_tag_pulls_classify_to_production(self):
        lines = [request("https://stg.etisalat.eg/a"), ANALYTICS + "--> GET https://mab.etisalat.com.eg/x"]
        self.assertEqual(classify(lines, self.profile).cls, "production")
        self.assertEqual(classify(lines[1:], self.profile).cls, "production")

    def test_an_unlisted_host_from_a_non_http_tag_pulls_classify_to_unknown(self):
        lines = [request("https://stg.etisalat.eg/a"), ANALYTICS + "--> GET https://tracker.unlisted.example.test/c"]
        self.assertEqual(classify(lines, self.profile).cls, "unknown")

    def test_a_redirect_to_a_production_host_stops_the_watch(self):
        watch = BackendWatch(classify([request("https://stg.etisalat.eg/a")], self.profile), self.profile)
        self.assertEqual(watch.cls, "test")
        self.assertIsNone(watch.see(request("https://stg.etisalat.eg/login")))
        self.assertEqual(watch.see(response("https://mab.etisalat.com.eg/Saytar/rest/x")), "stop")
        self.assertEqual(watch.cls, "production")
        self.assertEqual(watch.trigger, ("mab.etisalat.com.eg", "production"))

    def test_a_production_host_under_an_analytics_tag_stops_the_watch(self):
        watch = BackendWatch(classify([request("https://stg.etisalat.eg/a")], self.profile), self.profile)
        self.assertEqual(watch.see(ANALYTICS + "<-- 200 OK https://mab.etisalat.com.eg/x (5ms)"), "stop")
        self.assertEqual(watch.cls, "production")

    def test_an_unlisted_host_in_a_non_http_line_is_said_in_the_note(self):
        said = "A production or unlisted host was seen in a log line that is not an HTTP client line; it still counts."
        stray = ANALYTICS + "--> GET https://tracker.unlisted.example.test/c"
        backend = classify([request("https://stg.etisalat.eg/a"), stray], self.profile)
        self.assertEqual(backend.cls, "unknown")
        self.assertIn(said, backend.note)
        self.assertIn("not seen", backend.note)
        self.assertNotIn(said, classify([request("https://stg.etisalat.eg/a")], self.profile).note)
        self.assertNotIn(said, classify([request("https://tracker.unlisted.example.test/c"), stray], self.profile).note)
        self.assertIn(said, classify([ANALYTICS + "--> GET https://mab.etisalat.com.eg/x"], self.profile).note)

    def test_a_test_host_from_a_non_http_tag_next_to_an_http_one_adds_no_evidence(self):
        lines = [request("https://stg.etisalat.eg/a"), ANALYTICS + "--> GET https://stg2.etisalat.eg/c"]
        self.profile["hosts"]["test"] = ["stg.etisalat.eg", "stg2.etisalat.eg"]
        try:
            self.assertEqual(classify(lines, self.profile).evidence, [("stg.etisalat.eg", "test")])
        finally:
            self.profile["hosts"]["test"] = ["stg.etisalat.eg"]

    def test_any_tag_reads_the_host_whatever_the_tag(self):
        line = ANALYTICS + "--> GET https://mab.etisalat.com.eg/x"
        self.assertIsNone(call_host(line, self.profile))
        self.assertEqual(call_host(line, self.profile, any_tag=True), "mab.etisalat.com.eg")

    def test_a_profiles_http_tags_replace_the_defaults(self):
        profile = dict(self.profile, http_tags=["analytics"])
        okhttp_line = request("https://stg.etisalat.eg/v1/profile")
        self.assertIsNone(call_host(okhttp_line, profile))
        self.assertEqual(call_host(ANALYTICS + "--> GET https://stg.etisalat.eg/t", profile), "stg.etisalat.eg")


class IsHttpTagTest(unittest.TestCase):
    def test_matches_a_tag_containing_a_listed_name_ignoring_case(self):
        self.assertTrue(redact.is_http_tag("okhttp.OkHttpClient"))
        self.assertTrue(redact.is_http_tag("OkHttp"))
        self.assertTrue(redact.is_http_tag("Analytics", ("analytics",)))

    def test_other_tags_do_not_match(self):
        self.assertFalse(redact.is_http_tag("Analytics"))
        self.assertFalse(redact.is_http_tag("Analytics", ()))


if __name__ == "__main__":
    unittest.main()
