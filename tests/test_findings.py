import unittest

from strata.detectors import Detection
from strata.manifest import Manifest
from strata.findings import Findings, replay_class, replay_command

PACKAGE = "com.etisalat"


def crash(signature="java.lang.NullPointerException|com.etisalat.Home.onResume", stack=None, **changes):
    values = dict(kind="crash", signature=signature, frame="com.etisalat.Home.onResume",
                  stack=stack or ["java.lang.NullPointerException: x", "at com.etisalat.Home.onResume(Home.kt:21)"],
                  time="12-16 10:00:05.000", pid=31687, detail="")
    values.update(changes)
    return Detection(**values)


def add(findings, detection, test="t1", burst=1, event=10, after=None, **more):
    return findings.add(detection, test=test, burst=burst, event=event, after=after, **more)


class FindingsTest(unittest.TestCase):
    def test_findings_are_grouped_by_kind_and_signature(self):
        findings = Findings("run-20261216-1000")
        first = add(findings, crash(), test="t1", burst=2, event=150)
        again = add(findings, crash(), test="t2", burst=1, event=40)
        same_test = add(findings, crash(), test="t2", burst=3, event=300)
        other_kind = add(findings, crash(kind="anr"), test="t2")
        other_signature = add(findings, crash(signature="java.lang.IllegalStateException|x"), test="t2")
        self.assertIs(first, again)
        self.assertIs(first, same_test)
        self.assertEqual((first["count"], first["tests"]), (3, ["t1", "t2"]))
        self.assertEqual(first["first"]["test"], "t1")
        self.assertEqual((first["first"]["burst"], first["first"]["event"]), (2, 150))
        self.assertEqual(len({id(f) for f in (first, other_kind, other_signature)}), 3)
        self.assertEqual(len(findings.all()), 3)

    def test_finding_has_every_schema_field(self):
        finding = add(Findings("run-1"), crash(), after="Process death")
        self.assertEqual(set(finding), {"id", "kind", "signature", "frame", "stack", "count", "tests", "first", "last",
                                        "history", "evidence", "replay"})
        self.assertEqual(set(finding["first"]), {"test", "burst", "event", "after", "approximate", "time"})
        self.assertEqual(set(finding["last"]), {"test", "burst", "event", "time"})
        self.assertEqual(set(finding["evidence"]), {"capture", "log", "logOmitted"})
        self.assertEqual(set(finding["replay"]), {"command", "class", "differs", "reproduced"})
        self.assertEqual(set(finding["replay"]["reproduced"]), {"times", "of"})
        self.assertEqual(finding["history"], {"state": "new"})
        self.assertEqual((finding["kind"], finding["frame"]), ("crash", "com.etisalat.Home.onResume"))
        self.assertEqual(finding["first"]["after"], "Process death")
        self.assertEqual(finding["first"]["time"], "12-16 10:00:05.000")

    def test_evidence_is_set_for_the_first_occurrence_and_can_be_completed_later(self):
        findings = Findings("run-1")
        capture = {"state": "kept", "reason": "", "offsetS": 1.0, "screen": "Home", "file": "evidence/F-0001.png"}
        finding = add(findings, crash(), evidence={"capture": capture, "log": ["a"]})
        add(findings, crash(), test="t2", evidence={"capture": {"state": "off"}, "log": ["b"]})
        self.assertEqual(finding["evidence"], {"capture": capture, "log": ["a"], "logOmitted": 0})
        findings.set_evidence("F-0001", log=["a", "b"])
        self.assertEqual(finding["evidence"]["log"], ["a", "b"])
        self.assertEqual(finding["evidence"]["capture"], capture)

    def test_a_repeat_updates_last_and_keeps_first(self):
        findings = Findings("run-1")
        first = add(findings, crash(time="12-16 10:00:05.000"), test="t1", burst=2, event=150)
        self.assertEqual(first["last"], {"test": "t1", "burst": 2, "event": 150, "time": "12-16 10:00:05.000"})
        add(findings, crash(time="12-16 10:20:00.000"), test="t2", burst=3, event=40)
        self.assertEqual(first["last"], {"test": "t2", "burst": 3, "event": 40, "time": "12-16 10:20:00.000"})
        self.assertEqual((first["first"]["test"], first["first"]["time"]), ("t1", "12-16 10:00:05.000"))

    def test_add_tells_whether_a_finding_is_new_so_evidence_is_taken_once(self):
        findings = Findings("run-1")
        first = add(findings, crash())
        self.assertTrue(findings.is_new(first["id"]))
        again = add(findings, crash(), test="t2")
        self.assertFalse(findings.is_new(again["id"]))
        self.assertTrue(findings.is_new(add(findings, crash(signature="other"))["id"]))
        with self.assertRaises(KeyError):
            findings.is_new("F-0099")

    def test_every_evidence_key_given_is_kept_and_an_unknown_id_is_a_clear_error(self):
        findings = Findings("run-1")
        dump = {"state": "kept", "reason": "", "file": "evidence/F-0001.ui.xml"}
        finding = add(findings, crash(), evidence={"capture": None, "log": ["a"], "uiDump": dump})
        self.assertEqual(finding["evidence"]["uiDump"], dump)
        for call in (lambda: findings.set_evidence("F-0099", log=["x"]),
                     lambda: findings.set_replay("F-0099", "same-input", [], 1, 2)):
            with self.assertRaises(KeyError) as raised:
                call()
            self.assertIn("F-0099", str(raised.exception))

    def test_first_position_is_test_burst_event_and_a_leak_is_approximate(self):
        findings = Findings("run-1")
        leak = Detection("leak", "ab12cd", "static Cache.activity", ["leak"], "12-16 10:10:00.000", 31687, "",
                         approximate=True)
        found = add(findings, leak, test="t3", burst=4, event=377)
        self.assertEqual({k: found["first"][k] for k in ("test", "burst", "event", "approximate")},
                         {"test": "t3", "burst": 4, "event": 377, "approximate": True})
        self.assertFalse(add(findings, crash())["first"]["approximate"])

    def test_finding_ids_are_sequential(self):
        findings = Findings("run-1")
        ids = [add(findings, crash(signature="s%d" % n))["id"] for n in range(3)]
        self.assertEqual(ids, ["F-0001", "F-0002", "F-0003"])
        self.assertEqual(add(findings, crash(signature="s1"))["id"], "F-0002")
        self.assertEqual(add(Findings("run-1", first_number=12), crash())["id"], "F-0012")
        self.assertEqual([f["id"] for f in findings.all()], ids)

    def test_stacks_are_redacted_when_stored(self):
        secret = "Bearer " + "abcdefghijklmnop"
        stack = ["java.lang.IllegalStateException: Authorization: " + secret, "at com.etisalat.Pay.run(Pay.kt:9)",
                 "message token=" + "abc123def456", "call 0100 123 4567 failed", "internal-id QZ-4411"]
        detection = crash(stack=stack)
        finding = add(Findings("run-1", redact_patterns=[r"QZ-\d+"]), detection)
        text = "\n".join(finding["stack"])
        for leaked in ("abcdefghijklmnop", "abc123def456", "123 4567", "QZ-4411"):
            self.assertNotIn(leaked, text)
        self.assertIn("at com.etisalat.Pay.run(Pay.kt:9)", finding["stack"])
        self.assertEqual(detection.stack, stack)  # the detection itself is not changed

    def test_signature_and_frame_are_redacted_before_they_group_and_are_stored(self):
        secret = "token=" + "abc123def456"
        findings = Findings("run-1", redact_patterns=[r"QZ-\d+"])
        first = add(findings, crash(kind="anr", signature="anr|com.etisalat.Pay " + secret + " /data/user/0/com.etisalat/files",
                                    frame="com.etisalat.Pay.run Bearer " + "abcdefghijklmnop QZ-4411"))
        text = first["signature"] + " " + first["frame"]
        for leaked in ("abc123def456", "abcdefghijklmnop", "QZ-4411"):
            self.assertNotIn(leaked, text)
        # two raw signatures that differ only in the secret are one finding
        other = add(findings, crash(kind="anr", signature="anr|com.etisalat.Pay token=zzzzzzzzzzzz /data/user/0/com.etisalat/files",
                                    frame="x"))
        self.assertIs(first, other)
        self.assertEqual(first["count"], 2)

    def test_replay_command_names_the_finding_and_the_run(self):
        self.assertEqual(replay_command("F-0007", "run-20261216-1403", until_first=True),
                         "strata replay F-0007 --run run-20261216-1403 --until-first")
        self.assertEqual(replay_command("t2", "run-20261216-1403"), "strata replay t2 --run run-20261216-1403")
        finding = add(Findings("run-20261216-1403", first_number=7), crash())
        self.assertEqual(finding["replay"]["command"], "strata replay F-0007 --run run-20261216-1403 --until-first")
        self.assertEqual(finding["replay"]["reproduced"], {"times": 0, "of": 0})

    def test_replay_class_and_what_differs(self):
        recorded = {
            "app": {"package": PACKAGE, "versionName": "5.1", "versionCode": 510, "buildType": "debug"},
            "backend": {"class": "test"},
            "device": {"model": "Pixel", "android": "14", "widthPx": 1080, "heightPx": 2400, "density": 420,
                       "rotation": 0, "fontScale": 1.0, "darkMode": False, "language": "en", "navigation": "gesture"},
            "start": {"cold": True, "snapshot": None, "loggedIn": True, "screen": {"id": "home", "confirmed": "confirmed"}},
        }
        self.assertEqual(replay_class(recorded, recorded), ("same-input-env", []))
        # lists changed: best effort, and the report says what
        changed = replay_class(recorded, recorded, lists_changed=["event lists rescaled to another screen size"])
        self.assertEqual(changed, ("best-effort", ["event lists rescaled to another screen size"]))
        # same lists, another build and device: same input, with what differs
        now = {key: dict(value) for key, value in recorded.items()}
        now["app"]["versionCode"] = 511
        now["device"]["model"] = "Other"
        cls, differs = replay_class(recorded, now)
        self.assertEqual(cls, "same-input")
        self.assertEqual(sorted(differs), ["app.versionCode: 510 -> 511", "device.model: Pixel -> Other"])
        # the starting state counts too
        now = {key: dict(value) for key, value in recorded.items()}
        now["start"] = dict(recorded["start"], loggedIn=False)
        self.assertEqual(replay_class(recorded, now), ("same-input", ["start.loggedIn: True -> False"]))
        # a field missing on either side was not compared: at most same-input, and it says which
        cls, differs = replay_class(recorded, {"app": {"versionCode": 510}})
        self.assertEqual(cls, "same-input")
        self.assertIn("app.package not compared", differs)
        self.assertIn("device.model not compared", differs)
        self.assertIn("start.screen.id not compared", differs)
        self.assertNotIn("app.versionCode not compared", differs)
        now = {key: dict(value) for key, value in recorded.items()}
        del now["device"]["fontScale"]
        self.assertEqual(replay_class(recorded, now), ("same-input", ["device.fontScale not compared"]))
        self.assertEqual(replay_class(now, recorded), ("same-input", ["device.fontScale not compared"]))
        # best-effort stays best-effort and lists both kinds
        cls, differs = replay_class(recorded, now, lists_changed=["rescaled"])
        self.assertEqual((cls, differs), ("best-effort", ["rescaled", "device.fontScale not compared"]))

    def test_a_value_the_manifest_writes_as_null_is_not_known_and_is_not_compared(self):
        def manifest(**device):
            return Manifest("unused", {"package": PACKAGE, "versionName": "5.1"}, {"class": "test"},
                            dict({"model": "Pixel", "fontScale": 1.0}, **device),
                            {"cold": True, "screen": {"id": None, "confirmed": None}}, {}, 1).to_dict()

        both_null = manifest(fontScale=None)
        self.assertIsNone(both_null["device"]["fontScale"])  # the key is there, with null
        cls, differs = replay_class(both_null, manifest(fontScale=None))
        self.assertEqual(cls, "same-input")
        self.assertIn("device.fontScale not compared", differs)
        self.assertIn("start.screen.id not compared", differs)
        self.assertFalse([d for d in differs if "->" in d])
        # null on one side is not a difference either
        for recorded, now in ((manifest(fontScale=None), manifest()), (manifest(), manifest(fontScale=None))):
            cls, differs = replay_class(recorded, now)
            self.assertEqual(cls, "same-input")
            self.assertIn("device.fontScale not compared", differs)
            self.assertFalse([d for d in differs if "fontScale:" in d])
        # a screen id known on both sides is compared again
        known = manifest()
        known["start"]["screen"]["id"] = "home"
        other = manifest()
        other["start"]["screen"]["id"] = "plans"
        self.assertIn("start.screen.id: home -> plans", replay_class(known, other)[1])

    def test_a_start_or_screen_that_is_not_a_record_is_not_compared(self):
        good = {"app": {"package": PACKAGE}, "start": {"cold": True, "screen": {"id": "home"}}}
        for label, start in (("start a list", ["x"]), ("start a text", "cold"), ("screen a list", {"screen": ["home"]}),
                             ("screen a text", {"screen": "home"})):
            for side in ("recorded", "current"):
                with self.subTest(label, side=side):
                    odd = {"start": start}
                    pair = (odd, good) if side == "recorded" else (good, odd)
                    cls, differs = replay_class(*pair)
                    self.assertEqual(cls, "same-input")
                    self.assertIn("start.screen.id not compared", differs)

    def test_a_manifest_that_is_not_a_record_is_not_compared(self):
        good = {"app": {"package": PACKAGE}, "start": {"cold": True, "screen": {"id": "home"}}}
        for odd in (["x"], "text", None):
            for side in ("recorded", "current"):
                with self.subTest(repr(odd), side=side):
                    cls, differs = replay_class(*((odd, good) if side == "recorded" else (good, odd)))
                    self.assertEqual(cls, "same-input")
                    self.assertIn("start.screen.id not compared", differs)


if __name__ == "__main__":
    unittest.main()
