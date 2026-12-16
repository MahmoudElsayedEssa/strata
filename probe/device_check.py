import json
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

PKG = "com.etisalat"
HERE = Path(__file__).resolve().parent
JOURNAL = Path.home() / ".strata-probe-journal.json"
PROD_HOSTS = {"mab.etisalat.com.eg", "digitalpayment.etisalat.eg", "www.etisalat.eg", "b2bapp.etisalat.eg", "chatbotapi.etisalat.com.eg", "chat.etisalat.eg"}
TEST_HOSTS = {"stg.etisalat.eg"}
NEUTRAL_HOSTS = {"analytics.etisalat.eg"}
SCREENS = ["MyUsage", "AccountHistory", "settings"]
CATALOGUE = {x["id"]: x for x in json.loads((HERE.parent / "design/prototype/fixtures/catalogue.json").read_text())["screens"]}


def redact(text):
    text = re.sub(r"eyJ[\w-]+\.[\w-]+\.[\w-]+", "<jwt>", text)
    text = re.sub(r"(https?://[^\s?]+)\?\S*", r"\1?<query>", text)
    text = re.sub(r"(?i)(authorization|cookie|set-cookie|jsessionid)[=:]\s*\S+", r"\1: <redacted>", text)
    text = re.sub(r"\b\d{8,}\b", "<digits>", text)
    return text


class Probe:
    def __init__(self, serial, out):
        self.serial, self.out = serial, Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.results, self.journal = {}, self.load_journal()

    def sh(self, cmd, timeout=30, raw=False):
        p = subprocess.run(["adb", "-s", self.serial, "shell", cmd], capture_output=True, timeout=timeout)
        return p.stdout if raw else p.stdout.decode("utf-8", "replace").strip()

    def save(self, name, text):
        (self.out / name).write_text(redact(text) + "\n")

    def record(self, item, verdict, finding, evidence=None):
        self.results[str(item)] = {"verdict": verdict, "finding": finding, "evidence": evidence}
        print(f"[{item:>2}] {verdict:<11} {finding}", flush=True)

    def load_journal(self):
        return json.loads(JOURNAL.read_text()) if JOURNAL.exists() else []

    def write_journal(self):
        JOURNAL.write_text(json.dumps(self.journal, indent=1))

    def change(self, key, read, apply, restore):
        original = self.sh(read)
        if not any(e["key"] == key for e in self.journal):
            self.journal.append({"key": key, "read": read, "original": original, "restore": restore.replace("{orig}", original)})
            self.write_journal()
        self.sh(apply)
        return original, self.sh(read)

    def restore_all(self):
        problems = []
        self.sh("pkill -f com.android.commands.monkey")
        self.sh("am task lock stop")
        for e in reversed(self.journal):
            self.sh(e["restore"])
            now = self.sh(e["read"])
            if now != e["original"]:
                time.sleep(1.5)
                now = self.sh(e["read"])
            if now != e["original"]:
                problems.append(f'{e["key"]}: expected {e["original"]!r}, now {now!r}')
        if not problems:
            self.journal = []
            JOURNAL.unlink(missing_ok=True)
        else:
            self.write_journal()
        return problems

    def device_time(self):
        return self.sh("date +'%m-%d %H:%M:%S.000'")

    def log_since(self, since, extra=""):
        return self.sh(f"logcat -d -v threadtime -T '{since}' {extra}", timeout=60)

    def pid(self):
        return self.sh(f"pidof {PKG}")

    def top(self):
        line = self.sh("dumpsys activity activities | grep -m1 -E 'topResumedActivity|ResumedActivity:'")
        m = re.search(r"u0 ([\w.]+)/([\w.$]+)", line)
        return (m.group(1), m.group(2)) if m else (None, line)

    def launcher(self):
        found = self.sh(f"cmd package query-activities --brief -a android.intent.action.MAIN -c android.intent.category.LAUNCHER {PKG}")
        comps = [l.strip() for l in found.splitlines() if l.strip().startswith(PKG + "/")]
        comp = next(c for c in comps if "leakcanary" not in c.lower())
        self.launchers = comps
        return self.sh(f"am start -W -n {comp}", timeout=60), comp

    def home(self):
        self.sh("input keyevent KEYCODE_HOME")
        time.sleep(1.5)

    def screencap_stats(self):
        raw = self.sh("screencap", raw=True, timeout=30)
        if len(raw) < 16:
            return None
        w, h = struct.unpack("<II", raw[:8])
        header = len(raw) - w * h * 4
        px = raw[header:]
        sample = {px[i:i + 3] for i in range(0, len(px), 4 * 997)}
        return {"w": w, "h": h, "distinctColours": len(sample)}


def run(serial, out):
    p = Probe(serial, out)
    if p.journal:
        print("Leftover journal found: restoring first")
        print("problems:", p.restore_all())
    t0 = p.device_time()
    info = {k: p.sh(f"getprop {v}") for k, v in [("model", "ro.product.model"), ("manufacturer", "ro.product.manufacturer"), ("android", "ro.build.version.release"), ("api", "ro.build.version.sdk"), ("logTag", "log.tag")]}
    p.save("device.txt", json.dumps(info, indent=1))
    p.sh("input keyevent KEYCODE_WAKEUP")
    locked = p.sh("dumpsys window | grep -m1 -E 'mKeyguardShowing|isKeyguardShowing|KeyguardShowing'")
    if "true" in locked.lower():
        print("The phone is locked: unlock it and run again.", locked)
        sys.exit(3)
    try:
        p.change("stay_on", "settings get global stay_on_while_plugged_in", "svc power stayon usb", "settings put global stay_on_while_plugged_in {orig}")
        dbg = "DEBUGGABLE" in p.sh(f"dumpsys package {PKG} | grep -m1 pkgFlags")
        runas = p.sh(f"run-as {PKG} id")
        p.record(5, "proven" if dbg and "uid=" in runas else "failed", f"pkgFlags DEBUGGABLE={dbg}; run-as works={'uid=' in runas}")

        p.change("log.tag.LeakCanary", "getprop log.tag.LeakCanary", "setprop log.tag.LeakCanary D", "setprop log.tag.LeakCanary '{orig}'")
        p.change("log.tag.STRATA", "getprop log.tag.STRATA", "setprop log.tag.STRATA I", "setprop log.tag.STRATA '{orig}'")
        launch_out, comp = p.launcher()
        p.save("am-start-launch.txt", launch_out)
        total = re.search(r"TotalTime: (\d+)", launch_out)
        time.sleep(10)
        pkg, act = p.top()
        logged_in = bool(act and "MainActivity" in act)
        p.record("login", "info", f"after launch top={act}; logged in={logged_in}; launch TotalTime={total.group(1) if total else None} ms")

        log = p.log_since(t0)
        http = [l for l in log.splitlines() if re.search(r"(-->|<--) ", l)]
        starts = [l for l in http if re.search(r"--> (GET|POST|PUT|DELETE|PATCH) https?://", l)]
        p.save("http-lines.txt", "\n".join(l for l in http if re.search(r"(-->|<--) (GET|POST|PUT|DELETE|PATCH|\d{3}|HTTP FAILED)", l))[:20000])
        hosts = {}
        for l in starts:
            h = re.search(r"https?://([^/:\s]+)", l).group(1)
            hosts[h] = hosts.get(h, 0) + 1
        durations = len([l for l in http if re.search(r"<-- \d{3} .*\(\d+ms", l)])
        tag = re.search(r"\s[VDIWEF] ([^:]+): -->", "\n".join(starts))
        p.record(6, "proven" if starts else "failed", f"{len(starts)} request lines, {durations} responses with a duration, tag={tag.group(1).strip() if tag else None}")
        kinds = {h: ("production" if h in PROD_HOSTS else "test" if h in TEST_HOSTS or h.startswith("10.") else "neutral" if h in NEUTRAL_HOSTS else "unlisted") for h in hosts}
        cls = "production" if "production" in kinds.values() else "test" if "test" in kinds.values() and "unlisted" not in kinds.values() else "unknown"
        p.record(7, "partial", f"this build classifies as {cls}; hosts {json.dumps({h: [kinds[h], n] for h, n in hosts.items()})}. Other variants not installed")
        opened = [l for l in log.splitlines() if re.search(r"(START u0|Displayed) .*" + re.escape(PKG), l)]
        p.save("screen-open-lines.txt", "\n".join(opened))
        p.record(9, "proven" if opened else "failed", f"{len(opened)} START/Displayed lines for the app")
        lc = [l for l in log.splitlines() if "LeakCanary" in l]
        p.save("leakcanary-lines.txt", "\n".join(lc[:40]))
        p.record(8, "partial" if lc else "failed", f"{len(lc)} LeakCanary lines visible after setprop D (no leak triggered, so the leak report format is not seen yet)")

        p.record("launchers", "info", f"launcher entries: {p.launchers}")
        pid = p.pid()
        if not pid:
            raise RuntimeError("app is not running after launch: " + str(p.top()))
        stat = p.sh(f"cat /proc/{pid}/stat")
        ps = p.sh(f"ps -p {pid} -o PID,RSS,NAME")
        gfx = p.sh(f"dumpsys gfxinfo {PKG}", timeout=60)
        t = time.time(); mem = p.sh(f"dumpsys meminfo {PKG}", timeout=60); mem_s = time.time() - t
        p.save("proc-stat.txt", stat); p.save("ps-rss.txt", ps); p.save("gfxinfo.txt", gfx); p.save("meminfo.txt", mem)
        fields = stat.rsplit(")", 1)[-1].split()
        ok18 = len(fields) > 13 and "RSS" in ps and "Janky frames" in gfx and "HISTOGRAM" in gfx and "TOTAL" in mem
        p.record(18, "proven" if ok18 else "failed", f"utime={fields[11] if len(fields) > 12 else '?'} stime={fields[12] if len(fields) > 12 else '?'} ticks; ps RSS ok={'RSS' in ps}; gfxinfo janky+histogram={'Janky frames' in gfx and 'HISTOGRAM' in gfx}; meminfo TOTAL={'TOTAL' in mem} in {mem_s:.1f}s")

        batch = f"dumpsys gfxinfo {PKG} | grep -E 'Total frames|Janky|HISTOGRAM'; cat /proc/{pid}/stat; ps -p {pid} -o RSS; dumpsys activity activities | grep -m1 topResumedActivity; screencap -p /data/local/tmp/strata-probe.png"
        times = []
        for _ in range(3):
            t = time.time(); p.sh(batch, timeout=60); times.append(round(time.time() - t, 2))
        p.sh("rm -f /data/local/tmp/strata-probe.png")
        lean = batch.replace("screencap -p /data/local/tmp/strata-probe.png", "screencap /data/local/tmp/strata-probe.raw")
        lean_t = []
        for _ in range(3):
            t = time.time(); p.sh(lean, timeout=60); lean_t.append(round(time.time() - t, 2))
        nocap = batch.replace("; screencap -p /data/local/tmp/strata-probe.png", "")
        t = time.time(); p.sh(nocap, timeout=60); nocap_t = round(time.time() - t, 2)
        p.sh("rm -f /data/local/tmp/strata-probe.raw")
        times = {"png": times, "raw": lean_t, "noCapture": nocap_t}
        p.record(19, "proven" if max(times["raw"]) <= 2 else "failed", f"one batched boundary read with a screenshot took {times} s (budget 2 s)")

        stats = p.screencap_stats()
        p.record(20, "partial", f"normal screen capture: {stats}; no FLAG_SECURE screen reachable by deeplink, so black-on-secure not seen")
        insets = p.sh("dumpsys window | grep -E 'InsetsSource.*(statusBars|navigationBars|systemGestures|mandatorySystemGestures)' | head -12")
        p.save("insets.txt", insets)
        p.record(10, "proven" if "statusBars" in insets else "failed", f"{len(insets.splitlines())} inset lines (status bar, navigation, gesture zones)")
        col = p.sh("cmd statusbar collapse; echo exit=$?")
        guard = {k: p.sh(f"settings get {k}") for k in ["global wifi_on", "global mobile_data", "global airplane_mode_on", "global bluetooth_on", "system accelerometer_rotation", "system screen_brightness", "global zen_mode"]}
        p.record(11, "proven" if "exit=0" in col and all(v != "null" for v in guard.values()) else "partial", f"collapse {col.splitlines()[-1]}; guard settings readable: {guard}")

        if logged_in:
            for sid in SCREENS:
                expected = (CATALOGUE[sid]["expectedActivity"] or "").rsplit(".", 1)[-1]
                out = p.sh(f"am start -W -n {PKG}/com.etisalat.view.splash.SplashActivity -a android.intent.action.VIEW -d 'https://app.eand.com.eg/?appScreen={sid}'", timeout=60)
                time.sleep(6)
                _, act = p.top()
                p.results.setdefault("4-screens", []).append({"screen": sid, "expected": expected, "top": act, "status": re.search(r"Status: (\w+)", out).group(1) if "Status" in out else None})
            hits = [s for s in p.results["4-screens"] if s["top"] and s["expected"] and s["top"].endswith(s["expected"])]
            p.record(4, "proven" if len(hits) == len(SCREENS) else "partial" if hits else "failed", f"deeplinks opened: {[(s['screen'], s['top']) for s in p.results['4-screens']]}")
            target = p.top()[1]
            p.home()
            p.launcher(); time.sleep(4)
            after_home = p.top()[1]
            p.home()
            before_pid = p.pid()
            p.sh(f"am kill {PKG}"); time.sleep(1.5)
            killed_by = "am kill" if not p.pid() else None
            if not killed_by:
                p.sh(f"run-as {PKG} kill -9 {p.pid()}"); time.sleep(1.5)
                killed_by = "run-as kill" if not p.pid() else None
            p.launcher(); time.sleep(8)
            restored = p.top()[1]
            p.record(14, "proven" if killed_by else "failed", f"process {before_pid} ended by {killed_by}")
            p.record(3, "proven" if after_home == target and restored == target else "partial", f"deeplinked screen {target}; launcher after Home -> {after_home}; launcher after process death -> {restored}")
        else:
            for i in (3, 4, 14):
                p.record(i, "not-tested", "app is not logged in")

        o, n = p.change("night", "cmd uimode night", "cmd uimode night yes", "cmd uimode night {orig_word}".replace("{orig_word}", "auto"))
        p.record("ST6", "proven" if "yes" in n else "failed", f"dark mode {o} -> {n}")
        o, n = p.change("font_scale", "settings get system font_scale", "settings put system font_scale 1.5", "settings put system font_scale {orig}")
        p.record("ST7", "proven" if n == "1.5" else "failed", f"font scale {o} -> {n}")

        p.change("accelerometer_rotation", "settings get system accelerometer_rotation", "settings put system accelerometer_rotation 0", "settings put system accelerometer_rotation {orig}")
        p.change("user_rotation", "settings get system user_rotation", "settings put system user_rotation 1", "settings put system user_rotation {orig}")
        time.sleep(3)
        cfg = p.sh(f"dumpsys activity activities | grep -A3 'topResumedActivity' ; dumpsys window | grep -m3 -E 'mCurrentRotation|mRotation='")
        p.save("rotation.txt", cfg)
        o, n = p.change("density", "wm density | tail -1", "wm density 260", "wm density reset")
        time.sleep(4)
        p.launcher(); time.sleep(5)
        win = p.sh(f"dumpsys window windows | grep -A80 'Window{{.* {PKG}/' | grep -m6 -E 'mFrame=|Configuration|mAttrs'")
        p.save("largescreen.txt", f"{n}\n{win}")
        wdp = re.findall(r"\bw(\d+)dp", win)
        land = bool(re.search(r"\bland\b", win))
        p.record(13, "proven" if wdp and int(wdp[0]) >= 600 else "partial", f"density {o} -> {n}; app config widths {wdp[:2]} dp; landscape in app config: {land}")
        p.sh("wm density reset")

        o, n = p.change("always_finish", "settings get global always_finish_activities", "settings put global always_finish_activities 1", "settings put global always_finish_activities {orig}")
        p.launcher(); time.sleep(6)
        before = p.sh(f"dumpsys activity activities | grep -c 'ActivityRecord{{.* {PKG}/'")
        p.home(); time.sleep(2)
        after = p.sh(f"dumpsys activity activities | grep -c 'ActivityRecord{{.* {PKG}/'")
        p.record(15, "proven" if after.isdigit() and before.isdigit() and int(after) < int(before) else "partial", f"setting {o} -> {n}; app activity records before Home {before}, after {after}")
        p.sh("settings put global always_finish_activities 0")

        o, n = p.change("app-locale", f"cmd locale get-app-locales {PKG} | tail -1", f"cmd locale set-app-locales {PKG} --locales ar", f"cmd locale set-app-locales {PKG} --locales ''")
        p.launcher(); time.sleep(8)
        p.sh("uiautomator dump /data/local/tmp/strata-ui.xml", timeout=60)
        ui = p.sh("cat /data/local/tmp/strata-ui.xml"); p.sh("rm -f /data/local/tmp/strata-ui.xml")
        arabic = len(re.findall(r"[؀-ۿ]", ui))
        latin = len(re.findall(r'text="[A-Za-z][^"]{2,}"', ui))
        p.save("ui-dump-after-ar.txt", "\n".join(re.findall(r'text="([^"]{2,60})"', ui)[:40]))
        p.record(16, "proven" if arabic > 20 else "failed", f"app locales {o} -> {n}; after relaunch the screen had {arabic} Arabic letters and {latin} English text items (top {p.top()[1]})")
        p.sh(f"cmd locale set-app-locales {PKG} --locales ''")

        perm = "android.permission.CAMERA"
        before = p.sh(f"dumpsys package {PKG} | grep -m1 '{perm}: granted'")
        p.journal.append({"key": "perm-camera", "read": f"dumpsys package {PKG} | grep -m1 '{perm}: granted'", "original": before, "restore": f"pm grant {PKG} {perm}; pm set-permission-flags {PKG} {perm} user-set"})
        p.write_journal()
        p.sh(f"pm revoke {PKG} {perm}"); time.sleep(1)
        revoked = p.sh(f"dumpsys package {PKG} | grep -m1 '{perm}: granted'")
        p.sh(f"pm grant {PKG} {perm}; pm set-permission-flags {PKG} {perm} user-set")
        back = p.sh(f"dumpsys package {PKG} | grep -m1 '{perm}: granted'")
        p.record(17, "proven" if back == before and "granted=false" in revoked else "partial", f"before [{before.strip()}] revoked [{revoked.strip()}] back [{back.strip()}]")

        o, n = p.change("wifi", "settings get global wifi_on", "svc wifi disable", "svc wifi enable")
        time.sleep(3)
        conn = p.sh("dumpsys connectivity | grep -m1 -E 'Active default network'")
        p.record("ST9", "proven" if n == "0" else "failed", f"wifi_on {o} -> {n}; {conn}")
        p.sh("svc wifi enable"); time.sleep(3)

        p.launcher(); time.sleep(5)
        task = p.sh(f"dumpsys activity activities | grep -m1 -E 'Task\\{{.*{PKG}' ")
        tid = re.search(r"#(\d+)", task)
        if tid:
            lock = p.sh(f"am task lock {tid.group(1)}; dumpsys activity activities | grep -m1 -i locktask")
            p.sh("am task lock stop")
            unlocked = p.sh("dumpsys activity activities | grep -m1 -i locktask")
            p.record(12, "proven" if re.search(r"LOCKED|PINNED", lock) and not re.search(r"=(LOCKED|PINNED)", unlocked) else "failed", f"lock: {lock.splitlines()[-1] if lock else ''} / after stop: {unlocked}")
        else:
            p.record(12, "not-tested", "task id not found")

        script = "type= raw events\ncount= 1\nspeed= 1.0\nstart data >>\nRunCmd(log -t STRATA probe-mark-1)\nDrag(640,1900,640,900,12)\nUserWait(600)\nDrag(640,900,640,1900,12)\nUserWait(600)\nRunCmd(log -t STRATA probe-mark-2)\nDispatchPress(KEYCODE_BACK)\nUserWait(600)\nRunCmd(log -t STRATA probe-mark-3)\n"
        p.sh(f"cat > /data/local/tmp/strata-probe.mks <<'EOF'\n{script}EOF")
        tm = p.device_time()
        mk = subprocess.run(["adb", "-s", serial, "shell", f"monkey -p {PKG} -f /data/local/tmp/strata-probe.mks --throttle 200 -v 1"], capture_output=True, timeout=120).stdout.decode("utf-8", "replace")
        p.sh("rm -f /data/local/tmp/strata-probe.mks")
        p.save("monkey-script-run.txt", mk)
        marks = [l for l in p.log_since(tm, "-s STRATA:I").splitlines() if "probe-mark" in l]
        p.save("monkey-marks.txt", "\n".join(marks))
        inj = re.search(r"Events injected: (\d+)", mk)
        p.record(1, "proven" if inj and "aborted" not in mk.lower() else "failed", f"monkey -f ran on Android {info['android']}: Events injected={inj.group(1) if inj else None}; no taps sent")
        p.record(2, "proven" if len(marks) >= 2 else "failed", f"{len(marks)} of 3 markers written to the device log from inside the script")
    finally:
        problems = p.restore_all()
        p.home()
        p.record("restore", "proven" if not problems else "failed", "every change put back and read back" if not problems else "; ".join(problems))
        (p.out / "probe-results.json").write_text(json.dumps({"device": info, "results": p.results}, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    if sys.argv[1] == "--restore":
        print(Probe(sys.argv[2], HERE / "restore-only").restore_all())
    else:
        run(sys.argv[1], sys.argv[2])
