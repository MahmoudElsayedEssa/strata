import tempfile
import unittest
from pathlib import Path

from strata.adb import DeviceTimeout
from strata.device import AppFacts
from strata.errors import Refused
from strata.journal import Journal
from strata.ready import (after_logout, keep_screen_on, on_login_screen, refuse_if_locked, screen_locked,
                          wait_for_unlock)
from tests.fakes import FakeDevice

WRITTEN = Path(__file__).parent / "fixtures" / "device" / "written"
LOCK = "dumpsys window | grep -E 'mKeyguardShowing|isKeyguardShowing'"
PACKAGE_TEXT = (WRITTEN / "dumpsys-package-com.etisalat.txt").read_text(encoding="utf-8")
PROFILE = {"login_activities": ["com.etisalat.view.login.LoginActivity"], "snapshot": "clean"}


def window(name):
    return (WRITTEN / "screens" / f"window-{name}.txt").read_text(encoding="utf-8")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class ReadyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.device = FakeDevice()
        self.clock = Clock()

    def test_locked_screen_is_seen(self):
        self.device.answers[LOCK] = window("locked")
        self.assertTrue(screen_locked(self.device))
        self.device.answers[LOCK] = window("unlocked")
        self.assertFalse(screen_locked(self.device))

    def test_unreadable_lock_state_counts_as_locked(self):
        self.device.answers[LOCK] = ""
        self.assertTrue(screen_locked(self.device))
        self.device.answers[LOCK] = "Permission denied"
        self.assertTrue(screen_locked(self.device))

    def test_locked_before_the_run_is_refused_saying_unlock(self):
        self.device.answers[LOCK] = window("locked")
        with self.assertRaises(Refused) as caught:
            refuse_if_locked(self.device)
        self.assertIn("nlock", str(caught.exception))
        self.device.answers[LOCK] = window("unlocked")
        refuse_if_locked(self.device)

    def test_lock_mid_run_waits_up_to_60_seconds(self):
        def state():
            self.device.answers[LOCK] = window("unlocked" if self.clock.now >= 30 else "locked")
        self.device.on(LOCK, state)
        self.assertTrue(wait_for_unlock(self.device, self.clock, self.clock.sleep))
        self.assertGreaterEqual(self.clock.now, 30)
        self.assertLess(self.clock.now, 60)
        self.clock.now = 0.0
        self.device.on(LOCK, lambda: self.device.answers.update({LOCK: window("locked")}))
        self.assertFalse(wait_for_unlock(self.device, self.clock, self.clock.sleep))
        self.assertEqual(self.clock.now, 60.0)
        self.assertTrue(wait_for_unlock(self.device, self.clock, self.clock.sleep, limit=0) is False)

    def test_screen_timeout_is_raised_through_the_journal(self):
        self.device.settings["system screen_off_timeout"] = "60000"
        journal = Journal(self.device, "phone-1", self.folder)
        seen = {}
        self.device.on("settings put system screen_off_timeout 1800000",
                       lambda: seen.update(entries=[e.key for e in journal.pending()]))
        change = keep_screen_on(journal)
        self.assertEqual(seen["entries"], ["settings system screen_off_timeout"])
        self.assertEqual((change.original, change.now, change.took), ("60000", "1800000", True))
        self.assertEqual(journal.restore(), [])
        self.assertEqual(self.device.settings["system screen_off_timeout"], "60000")
        self.assertIn("settings put system screen_off_timeout 60000", self.device.log)

    def test_login_screen_is_recognised_by_profile_activity_names(self):
        self.assertTrue(on_login_screen("com.etisalat.view.login.LoginActivity", PROFILE))
        self.assertTrue(on_login_screen("com.etisalat/.view.login.LoginActivity", PROFILE))
        self.assertFalse(on_login_screen("com.etisalat.view.home.HomeActivity", PROFILE))
        self.assertFalse(on_login_screen(None, PROFILE))
        self.assertFalse(on_login_screen("com.etisalat.view.login.LoginActivity", {}))

    def start_app(self, code=888, updated="2026-12-10 09:41:09"):
        app = AppFacts("com.etisalat", "88.8.8", code, True, "com.etisalat/.view.splash.SplashActivity")
        app.last_update_time = updated
        return app

    def test_logged_out_with_a_snapshot_loads_it_and_checks_the_build(self):
        self.device.answers["dumpsys package com.etisalat"] = PACKAGE_TEXT
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(), True)
        self.assertEqual(outcome, "continue")
        self.assertIn("emu avd snapshot load clean", self.device.log)
        self.assertLess(self.device.log.index("emu avd snapshot load clean"),
                        self.device.log.index("dumpsys package com.etisalat"))
        self.assertIn("clean", reason)

    def test_snapshot_load_waits_up_to_120_seconds(self):
        # 4b R11: loading a snapshot takes longer than the 30 s default
        timeouts = []

        class Recording(FakeDevice):
            def emu(self, command, timeout=30):
                timeouts.append(timeout)
                return super().emu(command, timeout)
        device = Recording(answers={"dumpsys package com.etisalat": PACKAGE_TEXT})
        after_logout(device, PROFILE, self.start_app(), True)
        self.assertEqual(timeouts, [120])

    def test_snapshot_with_another_build_interrupts_the_run(self):
        self.device.answers["dumpsys package com.etisalat"] = PACKAGE_TEXT.replace("versionCode=888", "versionCode=887")
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(), True)
        self.assertEqual(outcome, "interrupted")
        self.assertIn("different build", reason)
        self.device.answers["dumpsys package com.etisalat"] = PACKAGE_TEXT.replace("2026-12-10 09:41:09\n    installerPackageName", "2026-11-01 08:00:00\n    installerPackageName")
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(), True)
        self.assertEqual(outcome, "interrupted")
        self.assertIn("different build", reason)

    def test_snapshot_that_cannot_be_loaded_or_read_interrupts_the_run(self):
        self.device.emu_answers["avd snapshot load clean"] = "KO: no such snapshot"
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(), True)
        self.assertEqual(outcome, "interrupted")
        self.assertIn("clean", reason)
        self.assertNotIn("dumpsys package com.etisalat", self.device.log)
        self.device.emu_answers.clear()
        self.device.answers["dumpsys package com.etisalat"] = ""
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(), True)
        self.assertEqual(outcome, "interrupted")

    def test_unknown_build_on_either_side_interrupts_the_run(self):
        self.device.answers["dumpsys package com.etisalat"] = PACKAGE_TEXT
        plain = AppFacts("com.etisalat", "88.8.8", 888, True, "com.etisalat/.view.splash.SplashActivity")
        outcome, reason = after_logout(self.device, PROFILE, plain, True)
        self.assertEqual(outcome, "interrupted")
        self.assertIn("could not confirm", reason)
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(updated=None), True)
        self.assertEqual(outcome, "interrupted")
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(code=None), True)
        self.assertEqual(outcome, "interrupted")
        self.device.answers["dumpsys package com.etisalat"] = PACKAGE_TEXT.replace("lastUpdateTime=", "lastUpdate=")
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(), True)
        self.assertEqual(outcome, "interrupted")
        self.assertIn("could not confirm", reason)

    def test_snapshot_answer_must_start_with_ok(self):
        self.device.answers["dumpsys package com.etisalat"] = PACKAGE_TEXT
        for answer in ("", "something odd"):
            self.device.emu_answers["avd snapshot load clean"] = answer
            outcome, reason = after_logout(self.device, PROFILE, self.start_app(), True)
            self.assertEqual(outcome, "interrupted")
        self.assertNotIn("dumpsys package com.etisalat", self.device.log)

    def test_device_timeout_interrupts_the_run(self):
        def slow_emu(command, timeout=30):
            raise DeviceTimeout("No answer")
        self.device.emu = slow_emu
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(), True)
        self.assertEqual(outcome, "interrupted")
        self.assertIn("No answer", reason)
        fresh = FakeDevice()

        def slow_shell():
            raise DeviceTimeout("No answer from dumpsys")
        fresh.on("dumpsys package com.etisalat", slow_shell)
        outcome, reason = after_logout(fresh, PROFILE, self.start_app(), True)
        self.assertEqual(outcome, "interrupted")
        self.assertIn("No answer", reason)

    def test_logged_out_without_a_snapshot_marks_the_rest_not_run(self):
        outcome, reason = after_logout(self.device, {"snapshot": None}, self.start_app(), True)
        self.assertEqual((outcome, reason), ("interrupted", "not run: logged out"))
        self.assertEqual([c for c in self.device.log if c.startswith("emu")], [])

    def test_snapshot_is_never_loaded_on_a_real_phone(self):
        outcome, reason = after_logout(self.device, PROFILE, self.start_app(), False)
        self.assertEqual((outcome, reason), ("interrupted", "not run: logged out"))
        self.assertEqual([c for c in self.device.log if c.startswith("emu")], [])


if __name__ == "__main__":
    unittest.main()
