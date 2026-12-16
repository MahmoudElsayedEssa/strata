import json
import random
import re
import sys
from pathlib import Path

SCHEMA = "strata/1"
OUT = Path(__file__).resolve().parent / "fixtures"
APP_PREFIX = "com.etisalat"


def words(identifier):
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|_", " ", identifier).strip()
    return spaced[:1].upper() + spaced[1:].lower() if spaced else identifier


def catalogue(registry_path):
    src = Path(registry_path).read_text()
    screens = [{"id": "app", "name": "Whole app", "open": {"kind": "app"}, "expectedActivity": None, "confirm": "activity", "keywords": []}]
    seen = set()
    for block in re.findall(r"DeepLinkScreen\((.*?)\n        \)", src, re.S):
        sid = re.search(r'screenIdentifier\s*=\s*"([^"]+)"', block)
        if not sid or sid.group(1).lower() in seen:
            continue
        seen.add(sid.group(1).lower())
        cls = re.search(r"cls\s*=\s*([\w.]+)::class", block)
        activity = cls.group(1) if cls else None
        keywords = re.findall(r'"([^"]+)"', re.search(r"keywords\s*=\s*listOf\((.*?)\)", block, re.S).group(1)) if "keywords" in block else []
        single_activity = bool(activity and activity.endswith(".MainActivity"))
        screens.append({
            "id": sid.group(1),
            "name": words(sid.group(1)),
            "open": {"kind": "deeplink", "url": f"myeand://vgv47.app.goo.gl/?appScreen={sid.group(1)}"},
            "expectedActivity": activity,
            "confirm": "unconfirmed" if single_activity else "activity",
            "keywords": keywords[:6],
        })
    return screens


RECIPES = [
    {"name": "sweep", "noTap": True, "description": "Opens and scrolls each screen, then applies every stressor once.", "events": 120, "burst": 20, "throttleMs": 600,
     "mix": {"scroll": 85, "back": 15}, "stressors": {"rotation": 1, "largescreen": 1, "processdeath": 1, "background": 1, "darkmode": 1, "font": 1, "language": 1, "network": 1, "permission": 1}},
    {"name": "taps", "noTap": False, "description": "Random taps and swipes at a human pace.", "events": 1000, "burst": 100, "throttleMs": 250,
     "mix": {"tap": 60, "scroll": 30, "pinch": 5, "back": 5}, "stressors": {}},
    {"name": "fast", "noTap": False, "description": "Taps with no pause. Finds double-tap and tap-while-loading bugs.", "events": 2000, "burst": 200, "throttleMs": 0,
     "mix": {"tap": 85, "scroll": 10, "back": 5}, "stressors": {}},
    {"name": "restore", "noTap": False, "description": "Taps, then process death, background and theme changes.", "events": 800, "burst": 80, "throttleMs": 250,
     "mix": {"tap": 60, "scroll": 35, "back": 5}, "stressors": {"processdeath": 0.4, "background": 0.3, "darkmode": 0.25}},
    {"name": "rotate", "noTap": False, "description": "Taps with rotation and large-screen switches.", "events": 600, "burst": 60, "throttleMs": 250,
     "mix": {"tap": 60, "scroll": 35, "back": 5}, "stressors": {"rotation": 0.5, "largescreen": 0.3}},
    {"name": "offline", "noTap": False, "description": "Taps while the network drops and comes back.", "events": 800, "burst": 80, "throttleMs": 300,
     "mix": {"tap": 60, "scroll": 35, "back": 5}, "stressors": {"network": 0.5, "background": 0.15}},
    {"name": "bigtext", "noTap": False, "description": "Font scale 1.5 and slow scrolls, a capture every burst.", "events": 300, "burst": 50, "throttleMs": 400,
     "mix": {"tap": 30, "scroll": 70}, "stressors": {"font": 1}, "capturesEveryBurst": True},
    {"name": "chaos", "noTap": False, "description": "Everything at once, fast.", "events": 1500, "burst": 100, "throttleMs": 100,
     "mix": {"tap": 70, "scroll": 25, "pinch": 5}, "stressors": {"processdeath": 0.25, "background": 0.2, "darkmode": 0.15, "network": 0.25, "rotation": 0.2}},
]

STRESSOR_NAMES = {
    "rotation": "Rotation", "largescreen": "Large screen", "processdeath": "Process death", "background": "Background",
    "darkmode": "Dark mode", "font": "Font size", "language": "App language", "network": "Network off", "permission": "Permission revoke",
}

DEVICES = {
    "pixel": {"serial": "emulator-5554", "model": "Pixel 8", "manufacturer": "Google", "android": "15", "api": 35, "abi": "arm64-v8a",
              "emulator": True, "connection": "usb", "screen": {"widthPx": 1080, "heightPx": 2400, "density": 420}, "battery": {"level": 100, "tempC": 25.0}},
    "xiaomi": {"serial": "8a7b2c1d", "model": "Redmi Note 12", "manufacturer": "Xiaomi", "android": "13", "api": 33, "abi": "arm64-v8a",
               "emulator": False, "connection": "usb", "screen": {"widthPx": 1080, "heightPx": 2400, "density": 440}, "battery": {"level": 71, "tempC": 33.5}},
}
APPS = {
    "staging": {"package": "com.etisalat_testing", "versionName": "37.6.0", "versionCode": 10789, "buildType": "debug", "flavor": "staging", "debuggable": True},
    "prod": {"package": "com.etisalat", "versionName": "37.6.0", "versionCode": 10789, "buildType": "debug", "flavor": "prod", "debuggable": True},
}
BACKENDS = {
    "test": {"class": "test", "decidedAt": "14:02:09", "evidence": [
        {"host": "stg.etisalat.eg", "kind": "test", "calls": 14}, {"host": "10.195.5.179", "kind": "test", "calls": 2}, {"host": "analytics.etisalat.eg", "kind": "neutral", "calls": 3}],
        "notSeen": "Calls from web views, Flutter and image loading are not seen."},
    "production": {"class": "production", "decidedAt": "09:41:52", "evidence": [
        {"host": "mab.etisalat.com.eg", "kind": "production", "calls": 9}, {"host": "analytics.etisalat.eg", "kind": "neutral", "calls": 2}],
        "notSeen": "Calls from web views, Flutter and image loading are not seen."},
    "unknown": {"class": "unknown", "decidedAt": None, "evidence": [], "reason": "No HTTP lines seen yet. Open the app so it makes its first calls.",
                "notSeen": "Calls from web views, Flutter and image loading are not seen."},
}


def doctor(device, backend):
    checks = []
    if device == "xiaomi":
        checks.append({"id": "debug-logs", "status": "fail", "title": "Debug logs are hidden on this phone",
                       "detail": "This phone sets log.tag=I, so LeakCanary lines are dropped. Leaks will not be detected.",
                       "fix": "adb shell setprop log.tag.LeakCanary D"})
    if backend == "production":
        checks.append({"id": "backend", "status": "warn", "title": "Backend is production",
                       "detail": "Calls to mab.etisalat.com.eg were seen. Only no-tap recipes can run."})
    if backend == "unknown":
        checks.append({"id": "backend", "status": "warn", "title": "Backend not known yet",
                       "detail": "No HTTP lines seen. Until it is known, only no-tap recipes can run.", "fix": "strata doctor --open-app"})
    checks += [
        {"id": "adb", "status": "ok", "title": "adb found", "detail": "platform-tools 36.0.0"},
        {"id": "debuggable", "status": "ok", "title": "App is debuggable", "detail": "android:debuggable=true"},
        {"id": "logged-in", "status": "ok", "title": "Logged in", "detail": "MainActivity in front after launch"},
        {"id": "storage", "status": "ok", "title": "Free storage on the device", "detail": "18.2 GB"},
    ]
    return checks


SCENARIOS = [
    {"id": "emulator-staging", "label": "Emulator, staging build", "devices": ["pixel"], "app": "staging", "backend": "test", "pending": False, "runningRun": "run-20261216-1555"},
    {"id": "phone-prod", "label": "Xiaomi phone, prod debug build", "devices": ["xiaomi"], "app": "prod", "backend": "production", "pending": True, "runningRun": None, "firstRun": True},
    {"id": "unknown-backend", "label": "Emulator, backend unknown", "devices": ["pixel"], "app": "prod", "backend": "unknown", "pending": False, "runningRun": None},
    {"id": "two-devices", "label": "Two devices connected", "devices": ["pixel", "xiaomi"], "app": "staging", "backend": "test", "pending": False, "runningRun": None},
    {"id": "no-device", "label": "No device", "devices": [], "app": None, "backend": None, "pending": False, "runningRun": None},
]

PENDING = [
    {"kind": "setting", "key": "system font_scale", "original": "1.0", "current": "1.5", "since": "2026-12-16T11:20:04"},
    {"kind": "setting", "key": "ui night mode", "original": "no", "current": "yes", "since": "2026-12-16T11:20:31"},
    {"kind": "network", "key": "wifi", "original": "enabled", "current": "disabled", "since": "2026-12-16T11:21:02"},
]


def bursts_for(rnd, count, recipe, plan_findings, recoveries, escaped=(), done=None, empty=()):
    stressors = list(recipe["stressors"].items())
    out = []
    rss = rnd.randint(210, 260)
    for n in range(1, count + 1):
        if done is not None and n > done:
            out.append({"n": n, "state": "future"})
            continue
        burst = {"n": n, "seed": rnd.randint(1, 2**31 - 1), "events": 0 if n in empty else recipe["burst"], "rssMb": rss}
        rss += rnd.randint(-6, 11)
        if stressors and n > 1:
            name, rate = stressors[(n - 2) % len(stressors)] if recipe["noTap"] else rnd.choice(stressors)
            if recipe["noTap"] or rnd.random() < rate:
                effect = "no-effect" if name == "rotation" and recipe["name"] != "rotate" and rnd.random() < 0.6 else "applied"
                burst["stressor"] = {"name": name, "label": STRESSOR_NAMES[name], "effect": effect,
                                     "detail": "Screen is locked to portrait on a phone" if effect == "no-effect" else None}
        if n in plan_findings:
            burst["findings"] = plan_findings[n]
        if n in recoveries:
            burst["recovery"] = True
        if n in escaped:
            burst["escaped"] = "Wi-Fi was turned off by input and put back"
        out.append(burst)
    return out


def metrics(rnd, events, janky, http=True, latency=True, noise=None, cpu_at_least=True):
    m = {"frames": {"total": events * 9 + rnd.randint(0, 400), "jankyPct": janky,
                    "p50Ms": round(rnd.uniform(7, 10), 1), "p90Ms": round(rnd.uniform(14, 28), 1),
                    "p95Ms": round(rnd.uniform(24, 40), 1), "p99Ms": round(rnd.uniform(48, 120), 1),
                    "causes": {"slowUiThread": rnd.randint(10, 90), "slowDraw": rnd.randint(4, 40), "highInputLatency": rnd.randint(0, 12)}},
         "cpu": {"seconds": round(events * rnd.uniform(0.035, 0.06), 1), "atLeast": cpu_at_least},
         "memory": {"pssStartMb": rnd.randint(205, 230), "rssPeakMb": rnd.randint(270, 340), "pssEndMb": rnd.randint(230, 300)},
         "launchMs": [rnd.randint(620, 980) for _ in range(rnd.randint(1, 4))],
         "noise": noise or []}
    if http:
        m["http"] = {"requests": rnd.randint(30, 140), "errors": rnd.randint(0, 6),
                     "latencyP50Ms": rnd.randint(140, 260) if latency else None, "latencyP90Ms": rnd.randint(420, 1300) if latency else None,
                     "slowest": [{"endpoint": "GET /Saytar/rest/consumption/getConsumption", "p90Ms": 1840}, {"endpoint": "POST /Saytar/rest/profile/reload", "p90Ms": 1210}] if latency else [],
                     "latencyNote": None if latency else "latency not available: the app's response lines carry no duration"}
    else:
        m["http"] = {"requests": None, "errors": None, "latencyP50Ms": None, "latencyP90Ms": None, "slowest": [],
                     "latencyNote": "no HTTP lines visible on this device"}
    return m


def test(rnd, n, screen, recipe, state, bursts, met, findings=(), reason=None, confirmed="confirmed", events_sent=None):
    sent = events_sent if events_sent is not None else sum(b.get("events", 0) for b in bursts if b.get("state") != "future")
    return {"id": f"t{n}", "n": n, "screen": {"id": screen, "confirmed": confirmed},
            "recipe": {"name": recipe["name"], "noTap": recipe["noTap"]}, "seed": rnd.randint(1, 99999),
            "events": {"planned": recipe["events"], "sent": sent}, "state": state, "reason": reason,
            "bursts": bursts, "metrics": met, "findingIds": list(findings)}


def recipe(name):
    return next(r for r in RECIPES if r["name"] == name)


def run_completed():
    rnd = random.Random(1403)
    taps, restore, rotate, offline = recipe("taps"), recipe("restore"), recipe("rotate"), recipe("offline")
    tests = [
        test(rnd, 1, "MyUsage", taps, "passed", bursts_for(rnd, 10, taps, {}, set()), metrics(rnd, 1000, 8.2)),
        test(rnd, 2, "AccountHistory", restore, "found", bursts_for(rnd, 10, restore, {3: ["F-0007"], 8: ["F-0007"]}, {3, 8}), metrics(rnd, 800, 14.9, noise=["heap-dump"]), ["F-0007"]),
        test(rnd, 3, "SubscribedServices", rotate, "found", bursts_for(rnd, 10, rotate, {6: ["F-0008"]}, {6}, escaped={4}), metrics(rnd, 600, 11.3), ["F-0008", "F-0010"], confirmed="unconfirmed"),
        test(rnd, 4, "Recharge", taps, "aborted", [], metrics(rnd, 0, 0.0, http=False), reason="Screen did not open: not eligible for this line (postpaid)"),
        test(rnd, 5, "PayBill", offline, "found", bursts_for(rnd, 10, offline, {5: ["F-0009"]}, set()), metrics(rnd, 800, 9.7), ["F-0009"]),
        test(rnd, 6, "settings", restore, "passed", bursts_for(rnd, 10, restore, {}, set()), metrics(rnd, 800, 6.1)),
    ]
    tests[3]["events"]["sent"] = 0
    tests[3]["metrics"] = None
    findings = [
        {"id": "F-0007", "kind": "crash", "signature": "NullPointerException: getConsumption() on a null object reference",
         "frame": "at com.etisalat.view.consumption.ConsumptionActivity.onResume(ConsumptionActivity.kt:212)",
         "stack": ["java.lang.NullPointerException: Attempt to invoke virtual method 'getConsumption()' on a null object reference",
                   "at com.etisalat.view.consumption.ConsumptionActivity.onResume(ConsumptionActivity.kt:212)",
                   "at android.app.Instrumentation.callActivityOnResume(Instrumentation.java:1531)",
                   "at android.app.Activity.performResume(Activity.java:8735)"],
         "count": 2, "tests": ["t2"], "first": {"test": "t2", "burst": 3, "event": 241, "after": "Process death"},
         "history": {"state": "new"},
         "evidence": {"capture": {"state": "kept", "offsetS": 1.2, "screen": "Account history"},
                      "log": ["14:09:31.204 I ActivityTaskManager: START u0 {cmp=com.etisalat_testing/com.etisalat.view.consumption.ConsumptionActivity}",
                              "14:09:31.877 E AndroidRuntime: FATAL EXCEPTION: main",
                              "14:09:31.877 E AndroidRuntime: Process: com.etisalat_testing, PID: 18842",
                              "14:09:31.878 E AndroidRuntime: java.lang.NullPointerException: Attempt to invoke virtual method 'getConsumption()' on a null object reference",
                              "14:09:31.902 I ActivityManager: Process com.etisalat_testing (pid 18842) has died: fg TOP"]},
         "replay": {"command": "strata replay F-0007 --until-first", "class": "same-input", "differs": [], "reproduced": {"times": 2, "of": 2}}},
        {"id": "F-0008", "kind": "anr", "signature": "ANR in MainActivity: Input dispatching timed out (5001 ms)",
         "frame": "at com.etisalat.mvvm.presentation.screens.home.MainActivity.onConfigurationChanged(MainActivity.kt:418)",
         "stack": ["Input dispatching timed out (Waiting to send key event because the focused window has not finished processing all of the input events)",
                   "at com.etisalat.mvvm.presentation.screens.home.MainActivity.onConfigurationChanged(MainActivity.kt:418)"],
         "count": 1, "tests": ["t3"], "first": {"test": "t3", "burst": 6, "event": 537, "after": "Large screen"},
         "history": {"state": "seen", "seenCount": 4, "firstRun": "run-20261212-1630"},
         "evidence": {"capture": {"state": "withheld", "reason": "OTP screen is in no_capture_screens"}, "log": ["14:21:02.114 E ActivityManager: ANR in com.etisalat_testing (com.etisalat_testing/com.etisalat.mvvm.presentation.screens.home.MainActivity)",
                                                                                                        "14:21:02.114 E ActivityManager: Reason: Input dispatching timed out (5001 ms)"]},
         "replay": {"command": "strata replay F-0008 --until-first", "class": "same-input-env", "differs": [], "reproduced": {"times": 1, "of": 3}}},
        {"id": "F-0009", "kind": "http-loop", "signature": "GET /Saytar/rest/profile/reload called 14 times in 10 s",
         "frame": "after network came back", "stack": [],
         "count": 3, "tests": ["t5"], "first": {"test": "t5", "burst": 5, "event": 388, "after": "Network off"},
         "history": {"state": "quiet", "quietRuns": 3},
         "evidence": {"capture": {"state": "kept", "offsetS": 0.4, "screen": "Pay bill"},
                      "log": ["14:33:10.001 I okhttp.OkHttpClient: --> GET https://stg.etisalat.eg/Saytar/rest/profile/reload h2", "… 13 more in 9.6 s"]},
         "replay": {"command": "strata replay F-0009 --until-first", "class": "best-effort", "differs": ["Android version (14 then, 15 now)"], "reproduced": {"times": 0, "of": 1}}},
        {"id": "F-0010", "kind": "leak", "signature": "SubscribedServicesFragment leaked: retained by RxBus subscriber",
         "frame": "com.etisalat.utils.RxBus.subscribers → SubscribedServicesFragment", "stack": [],
         "count": 1, "tests": ["t3"], "first": {"test": "t3", "burst": None, "event": None, "after": None, "approximate": "first seen during test 3"},
         "history": {"state": "uncovered", "since": "2026-12-10"},
         "evidence": {"capture": {"state": "off", "reason": "Leaks have no picture"}, "log": ["14:24:48.330 D LeakCanary: 1 APPLICATION LEAKS", "14:24:48.331 D LeakCanary: ├─ com.etisalat.utils.RxBus instance"]},
         "replay": {"command": "strata replay t3 --run run-20261216-1403", "class": "same-input", "differs": [], "reproduced": {"times": 0, "of": 0}}},
    ]
    return {"schema": SCHEMA, "runId": "run-20261216-1403", "folder": "2026-12-16_14-03", "status": "completed", "exitCode": 1, "restored": True,
            "startedAt": "2026-12-16T14:03:11", "endedAt": "2026-12-16T14:41:55", "device": DEVICES["pixel"], "app": APPS["staging"], "backend": BACKENDS["test"],
            "plan": {"name": "smoke", "tests": len(tests)}, "tests": tests, "findings": findings,
            "skipped": [{"stressor": "language", "reason": "Needs a per-app language the app doesn't follow (spec item 16)"}],
            "notes": ["Text evidence is redacted on a best-effort basis.", "Captures show a logged-in account."], "stratErrors": []}


def run_interrupted_prod():
    rnd = random.Random(941)
    sweep = recipe("sweep")
    tests = [
        test(rnd, 1, "MyUsage", sweep, "passed", bursts_for(rnd, 6, sweep, {}, set()), metrics(rnd, 120, 5.4)),
        test(rnd, 2, "SubscribedServices", sweep, "passed", bursts_for(rnd, 6, sweep, {}, set()), metrics(rnd, 120, 7.9), confirmed="unconfirmed"),
        test(rnd, 3, "AccountHistory", sweep, "aborted", bursts_for(rnd, 6, sweep, {}, set(), done=3), metrics(rnd, 60, 6.6), reason="Device disconnected and did not come back within 60 s"),
        test(rnd, 4, "settings", sweep, "notrun", [], None, reason="Run interrupted: device lost"),
    ]
    tests[3]["events"]["sent"] = 0
    return {"schema": SCHEMA, "runId": "run-20261216-0942", "folder": "2026-12-16_09-42", "status": "interrupted", "reason": "Device disconnected (8a7b2c1d) and did not come back within 60 s",
            "exitCode": 4, "restored": False, "startedAt": "2026-12-16T09:42:05", "endedAt": "2026-12-16T09:51:40",
            "device": DEVICES["xiaomi"], "app": APPS["prod"], "backend": BACKENDS["production"], "acknowledged": "production backend, no-tap recipes",
            "plan": {"name": None, "tests": len(tests)}, "tests": tests, "findings": [],
            "skipped": [{"stressor": "largescreen", "reason": "Window stayed under 600dp on this phone (no effect)"}],
            "notes": ["No taps were sent: production backend.", "3 device changes were not put back: the device left before restore."], "stratErrors": []}


def run_refused():
    return {"schema": SCHEMA, "runId": "run-20261216-0939", "folder": "2026-12-16_09-39", "status": "refused", "exitCode": 2, "restored": True,
            "reason": "Recipe taps is not allowed on a production backend. Pick a no-tap recipe or use a staging or mockup build.",
            "startedAt": "2026-12-16T09:39:12", "endedAt": "2026-12-16T09:39:13", "device": DEVICES["xiaomi"], "app": APPS["prod"], "backend": BACKENDS["production"],
            "plan": {"name": None, "tests": 2}, "tests": [], "findings": [], "skipped": [], "notes": [], "stratErrors": []}


def run_live_and_events():
    rnd = random.Random(1555)
    taps, restore, offline, sweep = recipe("taps"), recipe("restore"), recipe("offline"), recipe("sweep")
    plan = [("MyUsage", taps), ("AccountHistory", restore), ("PayBill", offline), ("Offers", taps), ("Benefits", restore), ("LocateUs", taps), ("settings", offline), ("app", sweep)]
    tests = []
    events = [{"t": 0.0, "type": "run-started", "runId": "run-20261216-1555", "tests": len(plan)}]
    t = 0.0
    for i, (screen, rec) in enumerate(plan, start=1):
        count = rec["events"] // rec["burst"]
        findings = {4: ["F-0011"]} if i == 2 else {}
        recov = {4} if i == 2 else set()
        bursts = bursts_for(rnd, count, rec, findings, recov)
        state = "found" if findings else "passed"
        tests.append(test(rnd, i, screen, rec, state, bursts, metrics(rnd, rec["events"], round(rnd.uniform(5, 13), 1)), [f for fs in findings.values() for f in fs],
                          confirmed="unconfirmed" if screen in ("Offers", "Benefits") else "confirmed"))
        events.append({"t": round(t, 1), "type": "test-started", "test": f"t{i}", "screen": screen, "recipe": rec["name"], "bursts": count})
        for b in bursts:
            t += 1.0
            if b.get("stressor"):
                events.append({"t": round(t, 1), "type": "stressor", "test": f"t{i}", "burst": b["n"], **b["stressor"]})
            events.append({"t": round(t + 0.5, 1), "type": "burst", "test": f"t{i}", "burst": b["n"], "events": b["events"], "rssMb": b["rssMb"]})
            for f in b.get("findings", []):
                events.append({"t": round(t + 0.6, 1), "type": "finding", "test": f"t{i}", "burst": b["n"], "finding": f, "kind": "crash",
                               "signature": "IllegalStateException: Fragment not attached to a context", "frame": "at com.etisalat.view.history.AccountHistoryFragment.onDataLoaded(AccountHistoryFragment.kt:96)"})
            if b.get("recovery"):
                events.append({"t": round(t + 0.8, 1), "type": "recovery", "test": f"t{i}", "burst": b["n"], "detail": "Force-stopped, settings restored, screen reopened"})
        events.append({"t": round(t + 0.9, 1), "type": "test-ended", "test": f"t{i}", "state": state})
    events.append({"t": round(t + 1.5, 1), "type": "run-ended", "status": "completed", "exitCode": 1})
    results = {"schema": SCHEMA, "runId": "run-20261216-1555", "folder": "2026-12-16_15-55", "status": "running", "exitCode": None, "restored": None,
               "startedAt": "2026-12-16T15:55:02", "endedAt": None, "device": DEVICES["pixel"], "app": APPS["staging"], "backend": BACKENDS["test"],
               "plan": {"name": "screens-a", "tests": len(plan)}, "tests": tests, "findings": [], "skipped": [], "notes": [], "stratErrors": [],
               "estimateMin": 38}
    return results, events


def history(runs):
    rows = []
    for r in runs:
        states = {}
        for tt in r["tests"]:
            states[tt["state"]] = states.get(tt["state"], 0) + 1
        rows.append({"runId": r["runId"], "folder": r["folder"], "status": r["status"], "exitCode": r["exitCode"], "startedAt": r["startedAt"], "endedAt": r["endedAt"],
                     "device": r["device"]["model"], "app": f'{r["app"]["package"]} {r["app"]["versionName"]} {r["app"]["flavor"]}{r["app"]["buildType"].title()}',
                     "backend": r["backend"]["class"], "tests": states, "findings": len(r["findings"]), "restored": r["restored"], "reason": r.get("reason")})
    rows.append({"runId": "run-20261212-1630", "folder": "2026-12-12_16-30", "status": "completed", "exitCode": 1, "startedAt": "2026-12-12T16:30:00", "endedAt": "2026-12-12T17:05:12",
                 "device": "Pixel 8", "app": "com.etisalat_testing 37.5.2 stagingDebug", "backend": "test", "tests": {"passed": 5, "found": 1}, "findings": 1, "restored": True, "reason": None})
    trends = {"MyUsage": {"recipe": "taps", "jankyPct": [9.1, 8.7, 9.4, 8.9, 8.2], "cpuPer1k": [4.1, 4.0, 4.4, 4.2, 4.2]},
              "AccountHistory": {"recipe": "restore", "jankyPct": [10.2, 11.0, 10.8, 11.8, 14.9], "cpuPer1k": [5.1, 5.3, 5.2, 5.8, 6.6]}}
    return {"schema": SCHEMA, "runs": rows, "trends": trends}


def main(registry_path):
    OUT.mkdir(exist_ok=True)
    (OUT / "runs").mkdir(exist_ok=True)
    screens = catalogue(registry_path)
    completed, interrupted, refused = run_completed(), run_interrupted_prod(), run_refused()
    live, events = run_live_and_events()
    scenarios = []
    for s in SCENARIOS:
        scenarios.append({**s, "devices": [DEVICES[d] for d in s["devices"]], "app": APPS.get(s["app"]), "backend": BACKENDS.get(s["backend"]),
                          "doctor": doctor(s["devices"][0], s["backend"]) if s["devices"] else [], "pending": PENDING if s["pending"] else []})
    files = {
        "catalogue.json": {"schema": SCHEMA, "app": "MyEtisalat", "generatedFrom": "saytar/src/main/java/com/etisalat/deeplinking/models/DeeplinkRegistry.kt", "screens": screens},
        "recipes.json": {"schema": SCHEMA, "recipes": RECIPES, "stressors": STRESSOR_NAMES},
        "scenarios.json": {"schema": SCHEMA, "note": "Prototype only: device situations to switch between.", "scenarios": scenarios},
        "history.json": history([completed, interrupted, refused]),
        "runs/run-20261216-1403.json": completed,
        "runs/run-20261216-0942.json": interrupted,
        "runs/run-20261216-0939.json": refused,
        "runs/run-20261216-1555.json": live,
    }
    for name, data in files.items():
        (OUT / name).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    (OUT / "runs/run-20261216-1555.events.ndjson").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
    print(f"{len(screens)} screens, {len(events)} live events, files: {', '.join(files)}")


if __name__ == "__main__":
    main(sys.argv[1])
