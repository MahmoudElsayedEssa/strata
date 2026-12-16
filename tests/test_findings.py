import unittest

from strata.detectors import Detection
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
        self.assertEqual(set(finding), {"id", "kind", "signature", "frame", "stack", "count", "tests", "first",
                                        "history", "evidence", "replay"})
        self.assertEqual(set(finding["first"]), {"test", "burst", "event", "after", "approximate", "time"})
        self.assertEqual(set(finding["evidence"]), {"capture", "log"})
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
        self.assertEqual(finding["evidence"], {"capture": capture, "log": ["a"]})
        findings.set_evidence("F-0001", log=["a", "b"])
        self.assertEqual(finding["evidence"]["log"], ["a", "b"])
        self.assertEqual(finding["evidence"]["capture"], capture)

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
        # a field the other side does not know is no difference
        self.assertEqual(replay_class(recorded, {"app": {"versionCode": 510}}), ("same-input-env", []))


if __name__ == "__main__":
    unittest.main()
