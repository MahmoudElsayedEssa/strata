import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from strata import build_profile
from strata import profile as profiles
from strata.errors import Refused

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "profiles" / "sample"
SOURCE = ROOT / "tests" / "fixtures" / "source"

SOURCE_BLOCK = {
    "registry_file": "DeeplinkRegistry.kt",
    "registry_pattern": r'ScreenInfo\(screenIdentifier = "(?P<id>[^"]+)", cls = (?P<cls>[\w.]+)::class\.java'
                        r'(?:, extras = mapOf\((?P<extras>[^)]*)\))?(?:, searchName = "(?P<name>[^"]*)")?\)',
    "endpoint_pattern": r'@(?P<method>GET|POST|PUT|DELETE|PATCH)\("(?P<path>[^"]*)"\)',
    "blocked_words": {"en": ["pay", "confirm", "subscribe", "log out"], "ar": ["ادفع", "تأكيد", "تسجيل الخروج"]},
    "no_capture_words": ["otp", "card"],
}


def _case_insensitive():
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "probe"
        probe.mkdir()
        return (Path(tmp) / "PROBE").exists()


CASE_INSENSITIVE = _case_insensitive()


def make_profile(test, source=SOURCE_BLOCK):
    """A temp copy of the sample profile with a source block; returns the loaded profile."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    folder = Path(tmp.name) / "sample"
    shutil.copytree(SAMPLE, folder)
    data = json.loads((folder / "profile.json").read_text(encoding="utf-8"))
    if source is not None:
        data["source"] = copy.deepcopy(source)
    (folder / "profile.json").write_text(json.dumps(data), encoding="utf-8")
    return profiles.load_profile(folder)


def copy_repo(test):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    repo = Path(tmp.name) / "repo"
    shutil.copytree(SOURCE, repo)
    return repo


def by_id(proposal):
    return {s["id"]: s for s in proposal["screens"]}


class BuildProfileTest(unittest.TestCase):
    def build(self, **kw):
        return build_profile.build(make_profile(self, **kw), SOURCE)

    def test_screens_come_from_the_registry_with_source_and_evidence(self):
        screens = by_id(self.build())
        usage = screens["MyUsage"]
        self.assertEqual(usage["expectedActivity"], "com.example.shop.usage.UsageActivity")
        self.assertEqual(usage["name"], "My usage")
        self.assertEqual(usage["source"], "source-files")
        self.assertEqual(usage["evidence"], "DeeplinkRegistry.kt:10")
        card = screens["AddCard"]
        self.assertEqual(card["open"]["extras"], {"mode": "card", "step": "1"})
        self.assertEqual(card["evidence"], "DeeplinkRegistry.kt:13")
        for screen in screens.values():
            self.assertEqual(screen["source"], "source-files")

    def test_case_insensitive_duplicates_are_kept_once(self):
        proposal = self.build()
        self.assertEqual([s["id"] for s in proposal["screens"]], ["app", "MyUsage", "Home", "Plans", "AddCard"])
        self.assertTrue(any("myusage" in n and "MyUsage" in n for n in proposal["notes"]), proposal["notes"])

    def test_deeplink_url_comes_from_the_profile_template(self):
        screens = by_id(self.build())
        self.assertEqual(screens["MyUsage"]["open"],
                         {"kind": "deeplink", "url": "https://example.test/?appScreen=MyUsage"})
        self.assertEqual(screens["app"]["open"], {"kind": "app"})

    def test_without_a_template_a_screen_opens_by_its_activity(self):
        profile = make_profile(self)
        profile["open"]["deeplink_template"] = None
        screens = by_id(build_profile.build(profile, SOURCE))
        self.assertEqual(screens["AddCard"]["open"]["kind"], "activity")
        self.assertEqual(screens["AddCard"]["open"]["activity"], "com.example.shop.cards.AddCardActivity")

    def test_screen_in_a_shared_activity_is_marked_unconfirmed(self):
        screens = by_id(self.build())
        self.assertEqual(screens["Home"]["confirm"], "unconfirmed")
        self.assertEqual(screens["Plans"]["confirm"], "unconfirmed")
        self.assertEqual(screens["MyUsage"]["confirm"], "activity")
        self.assertEqual(screens["AddCard"]["confirm"], "activity")

    def test_blocked_texts_come_from_strings_in_english_and_arabic(self):
        blocked = self.build()["blockedTexts"]
        english = {b["text"] for b in blocked if b["lang"] == "en"}
        arabic = {b["text"] for b in blocked if b["lang"] == "ar"}
        self.assertEqual(english, {"Pay now", "Confirm the order", "Subscribe to this plan", "Log out", "Pay later"})
        self.assertEqual(arabic, {"ادفع الآن", "تأكيد الطلب", "تسجيل الخروج"})
        pay = next(b for b in blocked if b["text"] == "Pay now")
        self.assertEqual(pay["evidence"], "values/strings.xml:4")
        self.assertEqual(pay["name"], "pay_now")

    def test_no_capture_candidates_are_listed_not_applied(self):
        profile = make_profile(self)
        before = copy.deepcopy(profile)
        proposal = build_profile.build(profile, SOURCE)
        candidates = proposal["noCaptureCandidates"]
        self.assertIn(("screen", "AddCard"), [(c["kind"], c["id"]) for c in candidates])
        self.assertIn(("string", "otp_hint"), [(c["kind"], c["id"]) for c in candidates])
        self.assertIn(("string", "card_number_label"), [(c["kind"], c["id"]) for c in candidates])
        self.assertNotIn("usage_title", [c["id"] for c in candidates])
        self.assertEqual(profile, before)
        self.assertEqual(profile["no_capture_screens"], ["PinEntryActivity"])
        self.assertFalse(any(s["noCapture"] for s in proposal["screens"]))

    def test_endpoints_are_listed_for_http_grouping(self):
        endpoints = self.build()["endpoints"]
        self.assertEqual([(e["method"], e["path"]) for e in endpoints],
                         [("GET", "/v1/users/{id}"), ("POST", "/v1/orders")])
        self.assertEqual(endpoints[0]["evidence"], "UsersApi.kt:9")

    def test_without_codesoul_markers_and_flags_are_empty_and_the_note_says_so(self):
        proposal = self.build()
        for screen in proposal["screens"]:
            self.assertEqual(screen["marker"], {"ids": [], "texts": []})
            self.assertEqual(screen["gatedBy"], [])
        self.assertTrue(any("Codesoul" in n and "marker" in n and "flag" in n for n in proposal["notes"]),
                        proposal["notes"])

    def test_the_proposal_is_a_catalogue_the_loader_accepts(self):
        profile = make_profile(self)
        path = build_profile.write_proposed(profile, SOURCE)
        self.assertEqual(path.name, "catalogue.proposed.json")
        shutil.copy(path, path.with_name("catalogue.json"))
        screens = profiles.load_catalogue(profile)
        self.assertEqual([s["id"] for s in screens], ["app", "MyUsage", "Home", "Plans", "AddCard"])

    def test_build_never_writes_into_the_app_repo(self):
        repo = copy_repo(self)

        def snapshot():
            return {str(p.relative_to(repo)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                    for p in sorted(repo.rglob("*"))}
        before = snapshot()
        profile = make_profile(self)
        build_profile.write_proposed(profile, repo)
        self.assertEqual(snapshot(), before)
        self.assertTrue((Path(profile["_folder"]) / "catalogue.proposed.json").is_file())

    def test_a_profile_folder_inside_the_app_repo_is_refused(self):
        repo = copy_repo(self)
        folder = repo / "profile"
        shutil.copytree(SAMPLE, folder)
        data = json.loads((folder / "profile.json").read_text(encoding="utf-8"))
        data["source"] = SOURCE_BLOCK
        (folder / "profile.json").write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(Refused) as caught:
            build_profile.write_proposed(profiles.load_profile(folder), repo)
        self.assertIn("app repo", str(caught.exception))
        self.assertFalse((folder / "catalogue.proposed.json").exists())

    def test_build_never_overwrites_the_reviewed_catalogue(self):
        profile = make_profile(self)
        reviewed = Path(profile["_folder"]) / "catalogue.json"
        before = reviewed.read_bytes()
        build_profile.write_proposed(profile, SOURCE)
        self.assertEqual(reviewed.read_bytes(), before)
        self.assertTrue((Path(profile["_folder"]) / "catalogue.proposed.json").is_file())

    def test_a_profile_without_a_registry_is_refused_naming_the_key(self):
        for source in (None, {"endpoint_pattern": SOURCE_BLOCK["endpoint_pattern"]}):
            with self.assertRaises(Refused) as caught:
                build_profile.build(make_profile(self, source=source), SOURCE)
            self.assertIn("source.registry_file", str(caught.exception))
            self.assertIn("source.registry_pattern", str(caught.exception))

    def test_a_missing_or_unreadable_repo_or_registry_is_refused(self):
        profile = make_profile(self)
        with self.assertRaises(Refused) as caught:
            build_profile.build(profile, SOURCE / "nope")
        self.assertIn("nope", str(caught.exception))
        with self.assertRaises(Refused) as caught:
            build_profile.build(profile, SOURCE / "values")
        self.assertIn("DeeplinkRegistry.kt", str(caught.exception))

    def test_a_registry_with_no_match_is_refused_not_an_empty_catalogue(self):
        source = dict(SOURCE_BLOCK, registry_pattern=r'Nothing\("(?P<id>x)", (?P<cls>y)\)')
        with self.assertRaises(Refused) as caught:
            build_profile.build(make_profile(self, source=source), SOURCE)
        self.assertIn("registry_pattern", str(caught.exception))

    def test_a_blocked_text_in_another_values_file_is_found(self):
        blocked = self.build()["blockedTexts"]
        later = [b for b in blocked if b["text"] == "Pay later"]
        self.assertEqual([(b["name"], b["evidence"]) for b in later], [("pay_later", "values/extra_texts.xml:3")])

    def test_blocked_texts_and_empty_no_capture_words_are_noted(self):
        notes = self.build()["notes"]
        self.assertTrue(any("blockedTexts" in n and "blocked.texts" in n for n in notes), notes)
        source = dict(SOURCE_BLOCK, no_capture_words=[])
        notes = self.build(source=source)["notes"]
        self.assertTrue(any("no_capture_words" in n for n in notes), notes)

    def test_an_unreadable_source_file_is_skipped_with_a_note_not_a_refusal(self):
        repo = copy_repo(self)
        (repo / "Legacy.java").write_bytes("// caf\xe9 \xff\xfe".encode("latin-1"))
        os.symlink(repo / "gone.kt", repo / "Dangling.kt")
        expected = build_profile.build(make_profile(self), SOURCE)
        proposal = build_profile.build(make_profile(self), repo)
        self.assertEqual(proposal["screens"], expected["screens"])
        self.assertEqual(proposal["endpoints"], expected["endpoints"])
        for name in ("Legacy.java", "Dangling.kt"):
            self.assertTrue(any(name in n and "Skipped" in n for n in proposal["notes"]), (name, proposal["notes"]))

    def test_an_unreadable_registry_is_still_refused(self):
        repo = copy_repo(self)
        (repo / "DeeplinkRegistry.kt").write_bytes(b"\xff\xfe\x00bad")
        with self.assertRaises(Refused) as caught:
            build_profile.build(make_profile(self), repo)
        self.assertIn("DeeplinkRegistry.kt", str(caught.exception))

    def test_a_match_with_an_empty_group_is_skipped_with_a_note(self):
        repo = copy_repo(self)
        registry = repo / "DeeplinkRegistry.kt"
        registry.write_text(registry.read_text(encoding="utf-8").replace(
            "    )\n}", '        ScreenInfo(screenIdentifier = "NoClass")\n    )\n}'), encoding="utf-8")
        (repo / "Odd.kt").write_text("@GET()\nfun odd()\n", encoding="utf-8")
        source = dict(SOURCE_BLOCK,
                      registry_pattern=r'ScreenInfo\(screenIdentifier = "(?P<id>[^"]+)"(?:, cls = (?P<cls>[\w.]+)::class\.java)?',
                      endpoint_pattern=r'@(?P<method>GET|POST)\((?:"(?P<path>[^"]*)")?\)')
        proposal = build_profile.build(make_profile(self, source=source), repo)
        self.assertNotIn("NoClass", by_id(proposal))
        self.assertIn("MyUsage", by_id(proposal))
        self.assertTrue(any("NoClass" in n and "Skipped" in n for n in proposal["notes"]), proposal["notes"])
        self.assertTrue(any("Odd.kt" in n and "Skipped" in n for n in proposal["notes"]), proposal["notes"])
        self.assertEqual(len(proposal["endpoints"]), 2)

    def test_a_byte_order_mark_does_not_hide_the_package_line(self):
        repo = copy_repo(self)
        registry = repo / "DeeplinkRegistry.kt"
        text = registry.read_text(encoding="utf-8").replace("import com.example.shop.HomeActivity\n", "")
        registry.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
        screens = by_id(build_profile.build(make_profile(self), repo))
        self.assertEqual(screens["Home"]["expectedActivity"], "com.example.shop.deeplink.HomeActivity")

    @unittest.skipUnless(CASE_INSENSITIVE, "needs a case-insensitive file system")
    def test_a_profile_folder_in_the_repo_under_another_letter_case_is_refused(self):
        repo = copy_repo(self)
        folder = repo / "prof2"
        shutil.copytree(SAMPLE, folder)
        data = json.loads((folder / "profile.json").read_text(encoding="utf-8"))
        data["source"] = SOURCE_BLOCK
        (folder / "profile.json").write_text(json.dumps(data), encoding="utf-8")
        shouting = Path(str(folder).replace(repo.name, repo.name.upper()))
        profile = profiles.load_profile(shouting)
        with self.assertRaises(Refused):
            build_profile.write_proposed(profile, repo)
        self.assertFalse((folder / "catalogue.proposed.json").exists())


if __name__ == "__main__":
    unittest.main()
