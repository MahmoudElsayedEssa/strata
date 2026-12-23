"""Profile file and loader (FR-SC1, FR-SC6, FR-D3, NFR-10, R5, R9)."""
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from strata import profile as profile_module, redact
from strata.errors import Refused
from strata.profile import available_profiles, load_catalogue, load_profile, search

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "profiles" / "sample"
GONE = object()


def sample_profile():
    return json.loads((SAMPLE / "profile.json").read_text(encoding="utf-8"))


def sample_screens():
    return json.loads((SAMPLE / "catalogue.json").read_text(encoding="utf-8"))["screens"]


class ProfileCase(unittest.TestCase):
    def folder(self, profile=None, screens=None, **changes):
        """A temp profile folder: the sample, with `changes` applied (GONE removes a key)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = profile if profile is not None else sample_profile()
        for key, value in changes.items():
            if value is GONE:
                data.pop(key, None)
            else:
                data[key] = value
        path = Path(tmp.name)
        (path / "profile.json").write_text(json.dumps(data), encoding="utf-8")
        if screens is not None:
            (path / "catalogue.json").write_text(
                json.dumps({"schema": "strata/1", "screens": screens}), encoding="utf-8")
        return path

    def refused(self, folder):
        with self.assertRaises(Refused) as caught:
            load_profile(str(folder))
        return str(caught.exception)


class ProfileLoadTest(ProfileCase):
    def test_a_very_deep_profile_is_refused(self):
        folder = self.folder()
        (folder / "profile.json").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        message = self.refused(folder)
        self.assertIn("profile.json", message)

    def test_a_profile_path_with_a_nul_is_refused(self):
        with self.assertRaises(Refused) as caught:
            load_profile(str(SAMPLE) + "\0x")
        self.assertIn("\\x00", str(caught.exception))
        self.assertNotIn("\0", str(caught.exception))
        with self.assertRaises(Refused) as caught:
            profile_module._read_json(Path("profile\0.json"), "profile")
        self.assertIn("profile", str(caught.exception))
        self.assertIn("\\x00", str(caught.exception))
        self.assertNotIn("\0", str(caught.exception))

    def test_profile_loads_with_defaults(self):
        profile = load_profile(str(SAMPLE))
        self.assertEqual(profile["packages"], ["com.example.shop", "com.example.shop_testing"])
        self.assertEqual(profile["http_tags"], list(redact.HTTP_TAGS))
        patterns = profile["http_patterns"]
        self.assertEqual(patterns["request"], redact.DEFAULT_HTTP_PATTERNS["request"])
        self.assertEqual(patterns["response"], redact.DEFAULT_HTTP_PATTERNS["response"])
        self.assertEqual(patterns["failed"], r"^<-- HTTP FAILED: (?P<error>.+)$")
        self.assertEqual(profile["redact_patterns"], [])
        self.assertEqual(profile["blocked_screens"], [])
        self.assertEqual(profile["hot_battery_c"], 40)
        self.assertIsNone(profile["snapshot"])
        self.assertIsInstance(profile, dict)

    def test_bad_regex_is_refused_at_load(self):
        folder = self.folder(redact_patterns=["fine", "(unclosed"])
        message = self.refused(folder)
        self.assertIn(str(folder / "profile.json"), message)
        self.assertIn("redact_patterns[1]", message)
        try:
            re.compile("(unclosed")
        except re.error as err:
            self.assertIn(str(err), message)

    def test_good_extra_patterns_load(self):
        profile = load_profile(str(self.folder(redact_patterns=[r"otp=\d+"])))
        self.assertEqual(profile["redact_patterns"], [r"otp=\d+"])

    def test_http_pattern_without_its_groups_is_refused(self):
        cases = [
            ("request", r"^--> (?P<method>[A-Z]+) https?://\S+", "url"),
            ("request", r"^--> [A-Z]+ (?P<url>https?://\S+)", "method"),
            ("response", r"^<-- (?P<status>\d{3}) \S+", "url"),
            ("response", r"^<-- \d{3} (?P<url>https?://\S+)", "status"),
        ]
        for key, pattern, group in cases:
            with self.subTest(key=key, group=group):
                message = self.refused(self.folder(http_patterns={key: pattern}))
                self.assertIn("http_patterns." + key, message)
                self.assertIn(group, message)

    def test_failed_pattern_needs_an_error_group(self):
        message = self.refused(self.folder(http_patterns={"failed": r"^<-- HTTP FAILED"}))
        self.assertIn("http_patterns.failed", message)
        self.assertIn("error", message)
        ok = load_profile(str(self.folder(http_patterns={"failed": r"^FAILED (?P<error>.+)$"})))
        self.assertEqual(ok["http_patterns"]["failed"], r"^FAILED (?P<error>.+)$")

    def test_http_tags_come_from_the_profile(self):
        profile = load_profile(str(self.folder(http_tags=["MyHttp"])))
        self.assertEqual(profile["http_tags"], ["MyHttp"])
        message = self.refused(self.folder(http_tags=[]))
        self.assertIn("http_tags", message)

    def test_unknown_key_is_refused_with_the_closest_known_key(self):
        folder = self.folder(no_capure_screens=["PinEntryActivity"])
        message = self.refused(folder)
        self.assertIn("no_capure_screens", message)
        self.assertIn("no_capture_screens", message)
        self.assertIn(str(folder / "profile.json"), message)
        far = self.refused(self.folder(zzzzzz=1))
        self.assertIn("zzzzzz", far)

    def test_required_keys_are_checked(self):
        for key in ("packages", "hosts"):
            with self.subTest(key=key):
                message = self.refused(self.folder(**{key: GONE}))
                self.assertIn(key, message)
        self.assertIn("packages", self.refused(self.folder(packages=[])))

    def test_wrong_types_are_refused_naming_the_key(self):
        for key, value in (("hosts", ["a"]), ("no_capture_screens", "PinEntryActivity"),
                           ("hot_battery_c", "hot"), ("open", {"deeplink_template": "no placeholder"}),
                           ("open", {"entry_point": "x"})):
            with self.subTest(key=key, value=value):
                self.assertIn(key, self.refused(self.folder(**{key: value})))

    def test_launcher_activity_must_belong_to_the_profile_and_not_be_leakcanary(self):
        ok = load_profile(str(self.folder(launcher_activity="com.example.shop/.IconDefault")))
        self.assertEqual(ok["launcher_activity"], "com.example.shop/.IconDefault")
        other = self.refused(self.folder(launcher_activity="com.other/.Main"))
        self.assertIn("launcher_activity", other)
        self.assertIn("com.other", other)
        leak = self.refused(self.folder(
            launcher_activity="com.example.shop/leakcanary.internal.activity.LeakLauncherActivity"))
        self.assertIn("launcher_activity", leak)
        self.assertIn("LeakCanary", leak)
        self.assertIn("launcher_activity", self.refused(self.folder(launcher_activity="Main")))

    def test_source_block_is_checked(self):
        source = {"registry_file": "R.kt", "registry_pattern": r"(?P<id>\w+) (?P<cls>\w+)",
                  "endpoint_pattern": r"(?P<method>GET) (?P<path>/\S+)",
                  "blocked_words": {"en": ["blocked"], "ar": []}, "no_capture_words": ["otp"]}
        self.assertEqual(load_profile(str(self.folder(source=source)))["source"]["registry_file"], "R.kt")
        bad = dict(source, registry_pattern=r"(?P<id>\w+)")
        message = self.refused(self.folder(source=bad))
        self.assertIn("source.registry_pattern", message)
        self.assertIn("cls", message)

    def test_myetisalat_profile_is_valid(self):
        profile = load_profile("myetisalat")
        self.assertEqual(profile["packages"], ["com.etisalat", "com.etisalat_testing"])
        self.assertEqual(profile["hosts"], {"production": ["mab.etisalat.com.eg"],
                                            "test": ["stg.etisalat.eg"],
                                            "neutral": ["api.twistmena.com"]})
        self.assertEqual(profile["open"], {"entry_activity": "com.etisalat.view.splash.SplashActivity",
                                           "deeplink_template": "https://app.eand.com.eg/?appScreen={id}"})
        self.assertEqual(profile["app_frame_prefixes"], ["com.etisalat."])
        self.assertEqual(profile["no_capture_screens"],
                         ["SubscribeUsingNewCardActivity", "CashRoutingFlutterActivity"])
        self.assertIn("MainLoginActivity", profile["login_activities"])
        self.assertIn("CheckoutActivity", profile["blocked_screens"])
        self.assertEqual(profile["codesoul"], {"rules": "codesoul.rules.yaml", "branch": "Production"})
        self.assertIsNone(profile["snapshot"])
        self.assertIn("registry_file", profile["source"])

    def test_profile_by_name_or_path(self):
        by_name = load_profile("myetisalat")
        by_path = load_profile(str(SAMPLE))
        by_file = load_profile(str(SAMPLE / "profile.json"))
        self.assertEqual(by_name["name"], "myetisalat")
        self.assertEqual(by_path["packages"], by_file["packages"])
        with self.assertRaises(Refused) as caught:
            load_profile("nosuchapp")
        self.assertIn("nosuchapp", str(caught.exception))
        self.assertIn("myetisalat", str(caught.exception))

    def test_name_falls_back_to_the_resolved_folder_name(self):
        folder = self.folder(name=GONE)
        before = os.getcwd()
        self.addCleanup(os.chdir, before)
        os.chdir(folder)
        self.assertEqual(load_profile(".")["name"], folder.resolve().name)

    def test_names_with_a_colon_are_paths_not_profile_names(self):
        # "C:app" is a drive-relative path on Windows; it must not be looked up in profiles/.
        message = ""
        with self.assertRaises(Refused) as caught:
            load_profile("C:app")
        message = str(caught.exception)
        self.assertIn("no profile file there", message)
        self.assertNotIn("Available", message)

    def test_codesoul_rules_must_be_a_plain_file_name(self):
        ok = load_profile(str(self.folder(codesoul={"rules": "codesoul.rules.yaml", "branch": "Production"})))
        self.assertEqual(ok["codesoul"]["rules"], "codesoul.rules.yaml")
        for rules in ("../x.yaml", "sub/x.yaml", "sub\\x.yaml", "..", "/etc/passwd", "C:x.yaml"):
            with self.subTest(rules=rules):
                message = self.refused(self.folder(codesoul={"rules": rules, "branch": "Production"}))
                self.assertIn("codesoul.rules", message)

    def test_profile_that_is_not_json_is_refused_naming_the_file(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name) / "profile.json").write_text("{not json", encoding="utf-8")
        message = self.refused(tmp.name)
        self.assertIn("profile.json", message)


class CatalogueTest(ProfileCase):
    def load(self, screens):
        return load_catalogue(load_profile(str(self.folder(screens=screens))))

    def refused_catalogue(self, screens):
        with self.assertRaises(Refused) as caught:
            self.load(screens)
        return str(caught.exception)

    def test_sample_catalogue_loads_with_defaults(self):
        screens = load_catalogue(load_profile(str(SAMPLE)))
        self.assertEqual([s["id"] for s in screens], ["app", "MyUsage", "Home", "PayBill"])
        home = screens[2]
        self.assertEqual(home["marker"], {"ids": [], "texts": []})
        self.assertEqual(home["gatedBy"], [])
        self.assertEqual(home["blocked"], {"ids": [], "texts": []})
        self.assertFalse(home["noCapture"])

    def test_names_that_reach_the_devices_shell_are_checked(self):
        bad = ("Foo;reboot", "Foo Bar", "$(id)", "a'b", ".Foo|x", "")
        for name in bad:
            with self.subTest(name=name):
                self.assertIn("open.activity", self.refused_catalogue([{"id": "a", "open": {"kind": "activity", "activity": name}, "expectedActivity": ".A"}]))
                self.assertIn("open.entry_activity", self.refused(self.folder(open={"entry_activity": name})))
                self.assertIn("launcher_activity", self.refused(self.folder(launcher_activity="com.example.shop/" + name)))
        self.assertIn("packages", self.refused(self.folder(packages=["com.x; reboot"])))
        screens = self.load([{"id": "a", "open": {"kind": "activity", "activity": ".Main$Inner"}, "expectedActivity": ".A"}])
        self.assertEqual(screens[0]["open"]["activity"], ".Main$Inner")

    def test_a_deeplink_needs_an_address_and_the_activity_it_is_sent_to(self):
        link = [{"id": "a", "open": {"kind": "deeplink"}, "expectedActivity": ".A"}]
        for opening, key in (({"deeplink_template": "https://x/{id}"}, "open.entry_activity"), ({"entry_activity": ".S"}, "open.url")):
            with self.subTest(key), self.assertRaises(Refused) as caught:
                load_catalogue(load_profile(str(self.folder(screens=link, open=opening))))
            self.assertIn(key, str(caught.exception))

    def test_the_shipped_profile_and_catalogue_load(self):
        for name in available_profiles():
            self.assertTrue(load_catalogue(load_profile(name)))

    def test_catalogue_entries_are_checked(self):
        base = sample_screens()
        dup = base + [dict(base[2], id="HOME")]
        message = self.refused_catalogue(dup)
        self.assertIn("catalogue.json", message)
        self.assertIn("HOME", message)
        bad_kind = [dict(base[2], open={"kind": "intent"})]
        message = self.refused_catalogue(bad_kind)
        self.assertIn("Home", message)
        self.assertIn("open.kind", message)
        no_expected = [{k: v for k, v in base[2].items() if k != "expectedActivity"}]
        message = self.refused_catalogue(no_expected)
        self.assertIn("Home", message)
        self.assertIn("expectedActivity", message)
        app_only = [{"id": "app", "name": "App", "open": {"kind": "app"}}]
        self.assertEqual(len(self.load(app_only)), 1)

    def test_more_entry_problems_are_refused(self):
        base = sample_screens()
        cases = [
            ({"id": ""}, "id"),
            ({"confirm": "guess"}, "confirm"),
            ({"confirm": "marker"}, "marker"),
            ({"source": "rumour"}, "source"),
            ({"keywords": "usage"}, "keywords"),
        ]
        for change, key in cases:
            with self.subTest(key=key):
                message = self.refused_catalogue([dict(base[2], **change)])
                self.assertIn(key, message)
        self.assertIn("activity", self.refused_catalogue([dict(base[3], open={"kind": "activity"})]))

    def test_also_activities_is_a_list_of_class_names(self):
        # FR-I4: more activities that belong to the screen, for the stay-on-screen check
        base = sample_screens()
        entry = dict(base[2], alsoActivities=["com.etisalat.view.A", ".view.B"])
        screens = self.load([entry])
        self.assertEqual(screens[0]["alsoActivities"], ["com.etisalat.view.A", ".view.B"])
        self.assertEqual(self.load([base[2]])[0]["alsoActivities"], [])
        for bad in ("com.etisalat.view.A", [1], {"a": "b"}):
            with self.subTest(bad=bad):
                message = self.refused_catalogue([dict(base[2], alsoActivities=bad)])
                self.assertIn("alsoActivities", message)
                self.assertIn(base[2]["id"], message)

    def test_unknown_keys_inside_open_and_gated_by_are_refused(self):
        base = sample_screens()
        with_extras = dict(base[3], open={"kind": "activity", "activity": "com.example.A", "extra": {"a": "b"}})
        message = self.refused_catalogue([with_extras])
        self.assertIn("PayBill.open.extra", message)
        self.assertIn("extras", message)
        for gates, key in (([{"flag": "f", "default": "yes"}], "default"),
                           ([{"flag": "f", "default": True, "deflt": 1}], "deflt"),
                           ([{"flag": "f"}], "default")):
            with self.subTest(gates=gates):
                self.assertIn(key, self.refused_catalogue([dict(base[2], gatedBy=gates)]))
        good = self.load([dict(base[2], gatedBy=[{"flag": "f", "default": False}])])
        self.assertEqual(good[0]["gatedBy"], [{"flag": "f", "default": False}])

    def test_missing_catalogue_says_how_to_build_one(self):
        profile = load_profile(str(self.folder()))
        with self.assertRaises(Refused) as caught:
            load_catalogue(profile)
        self.assertIn("catalogue.json", str(caught.exception))
        self.assertIn("strata profile build", str(caught.exception))

    def test_catalogue_that_is_not_json_is_refused(self):
        folder = self.folder()
        (folder / "catalogue.json").write_text("[oops", encoding="utf-8")
        with self.assertRaises(Refused) as caught:
            load_catalogue(load_profile(str(folder)))
        self.assertIn("catalogue.json", str(caught.exception))


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.screens = load_catalogue(load_profile(str(SAMPLE)))

    def ids(self, text):
        return [s["id"] for s in search(self.screens, text)]

    def test_search_matches_id_name_and_keywords_in_any_case(self):
        self.assertEqual(self.ids("usage"), ["MyUsage"])
        self.assertEqual(self.ids("MYUSAGE"), ["MyUsage"])
        self.assertEqual(self.ids("a bill"), ["PayBill"])
        self.assertEqual(self.ids("invoice"), ["PayBill"])

    def test_search_finds_arabic_keywords(self):
        self.assertEqual(self.ids("استهلاك"), ["MyUsage"])

    def test_empty_search_returns_everything(self):
        self.assertEqual(len(search(self.screens, "")), 4)
        self.assertEqual(len(search(self.screens, None)), 4)

    def test_no_match_returns_nothing(self):
        self.assertEqual(self.ids("zzz"), [])


if __name__ == "__main__":
    unittest.main()
