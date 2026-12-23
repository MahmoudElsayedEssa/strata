"""A simulated phone for end-to-end tests: Strata's own command line runs against it as a program of its own.

`adb` is a stand-in that runs each device command in this computer's shell, with small programs in place of the device's
tools (`tool.sh`, `monkey.py`). So the shell text, the open `adb shell`, a cable that is pulled and a signal are real;
what an Android version prints is not (that is what `tests/fixtures/device/` records). POSIX only.
"""
import json
import os
import signal
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = "com.example.app"
TOOLS = ("settings", "getprop", "dumpsys", "wm", "pm", "cmd", "svc", "am", "input", "uiautomator", "screencap", "ps", "pidof",
         "pkill", "date", "df", "log")
SETTINGS = {
    "system/accelerometer_rotation": "0", "system/user_rotation": "0", "system/accelerometer_rotation_inner": "0",
    "system/user_rotation_inner": "0", "system/font_scale": "1.0", "system/screen_brightness": "120",
    "system/screen_off_timeout": "30000", "global/wifi_on": "1", "global/mobile_data": "1", "global/airplane_mode_on": "0",
    "global/bluetooth_on": "0", "global/zen_mode": "0", "global/always_finish_activities": "0", "secure/navigation_mode": "2",
}
PROPERTIES = """[ro.build.version.sdk]: [36]
[ro.build.version.release]: [16]
[ro.product.model]: [Simulator]
[ro.product.manufacturer]: [Strata]
[ro.product.cpu.abi]: [arm64-v8a]
[ro.serialno]: [sim-1]
"""
PACKAGE = """Packages:
  Package [com.example.app] (1a2b3c):
    versionCode=42 minSdk=26 targetSdk=36
    versionName=1.2.3
    pkgFlags=[ DEBUGGABLE HAS_CODE ALLOW_CLEAR_USER_DATA ]
    lastUpdateTime=2026-12-20 10:00:00
      runtime permissions:
        android.permission.CAMERA: granted=true, flags=[ USER_SET|USER_SENSITIVE_WHEN_GRANTED]
"""
# (text, left, top, right, bottom, what a tap there does)
HOME = (("Details", 100, 500, 980, 650, "open:DetailsActivity"),
        ("Refresh", 100, 700, 980, 850, "say:<-- 500 https://api.test.example.com/v1/items (31ms)"),
        ("Pay now", 100, 900, 980, 1050, "open:PaymentActivity"),
        ("Notes", 100, 1100, 980, 1250, "none"))
DETAILS = (("Title", 100, 300, 980, 450, "none"),)


def supported():
    return os.name == "posix" and os.path.exists("/bin/sh") and hasattr(signal, "SIGHUP")


def ui_dump(items):
    """A `uiautomator dump` with one clickable element per item; one whose text starts with "web:" is a web view."""
    nodes = "".join(
        '<node index="%d" text="%s" resource-id="" class="%s" package="%s" content-desc="" clickable="true" '
        'enabled="true" password="false" bounds="[%d,%d][%d,%d]" />' % (i, text, "android.webkit.WebView" if text.startswith("web:") else "android.widget.Button", APP, left, top, right, bottom)
        for i, (text, left, top, right, bottom, _) in enumerate(items))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><hierarchy rotation="0"><node index="0" text="" resource-id="" '
            'class="android.widget.FrameLayout" package="%s" content-desc="" clickable="false" enabled="true" password="false" '
            'bounds="[0,0][1080,2400]">%s</node></hierarchy>' % (APP, nodes))


class Simulator:
    """The phone, a home folder for Strata and a profile, all in a temporary folder that `close()` removes."""

    def __init__(self, screens=None, host="api.test.example.com", cost=False):
        self._temporary = tempfile.TemporaryDirectory(prefix="strata-sim-")
        folder = Path(self._temporary.name).resolve()
        self.sim, self.home, self.profile = (folder / name for name in ("phone", "home", "profile"))
        self.runs, self.cost = self.home / "strata-runs", cost
        for made in (self.home, self.profile, self.sim / "bin", self.sim / "tmp", self.sim / "screens",
                     *(self.sim / "settings" / name for name in ("system", "global", "secure"))):
            made.mkdir(parents=True)
        for name, value in SETTINGS.items():
            self.write("settings/" + name, value + "\n")
        calls = "--> GET https://%s/v1/me\n<-- 200 https://%s/v1/me (12ms)\n" % (host, host)
        for name, text in {"props": PROPERTIES, "package": PACKAGE, "stack": "", "front": "com.android.launcher/.Home\n",
                           "pids": "4000\n", "night": "no\n", "override": "false/false\n", "locked": "false\n", "log": "", "taps": "", "connected": "",
                           "calls": calls, "boot_id": "5d0f8c1e-boot-1\n",
                           "monkey": "", "monkey_takes": "0", "radio_takes": "0"}.items():
            self.write(name, text)
        (self.sim / "picture").write_bytes(struct.pack("<IIII", 27, 60, 1, 0) + b"\x20\x40\x60\xff" * (27 * 60))
        self.set_screens(screens or {"HomeActivity": HOME, "DetailsActivity": DETAILS})
        self._install()
        self._write_profile()

    def _install(self):
        """Links, not copies: a virus scanner looks at every new program the first time it runs."""
        for name in TOOLS + ("monkey", "adb"):
            os.symlink(str(HERE / (name if name in ("monkey", "adb") else "tool.sh")), str(self.sim / "bin" / name))

    def _write_profile(self):
        (self.profile / "profile.json").write_text(json.dumps({
            "schema": "strata/1", "name": "sim", "packages": [APP], "app_frame_prefixes": [APP + "."],
            "hosts": {"production": ["api.example.com"], "test": ["api.test.example.com"]}, "http_tags": ["okhttp"],
            "http_patterns": {"request": r"^--> (?P<method>[A-Z]+) (?P<url>\S+)",
                              "response": r"^<-- (?P<status>\d{3}) (?P<url>\S+)(?: \((?P<ms>\d+)ms\))?"},
            "blocked_screens": [".PaymentActivity"], "login_activities": [".LoginActivity"],
            "open": {"entry_activity": ".SplashActivity", "deeplink_template": "https://example.com/?screen={id}"}}))
        (self.profile / "catalogue.json").write_text(json.dumps({"schema": "strata/1", "screens": [
            {"id": name, "name": name, "open": {"kind": "deeplink"}, "expectedActivity": ".%sActivity" % name,
             "confirm": "activity"} for name in ("Home", "Details")]}))

    def close(self):
        self._temporary.cleanup()

    # -- the phone ------------------------------------------------------------------------------

    def write(self, name, text):
        (self.sim / name).write_text(text, encoding="utf-8")

    def read(self, name):
        return (self.sim / name).read_text(encoding="utf-8")

    def set_screens(self, screens):
        for name, items in screens.items():
            self.write("screens/%s.xml" % name, ui_dump(items))
        self.write("actions.json", json.dumps({name: [item[1:] for item in items] for name, items in screens.items()}))

    def settings(self):
        """Every setting, with the display density and the night mode: what a run must leave as it found it."""
        root = self.sim / "settings"
        found = {str(path.relative_to(root)): path.read_text().strip() for path in sorted(root.glob("*/*"))}
        density = self.sim / "density"
        return dict(found, density=density.read_text().strip() if density.exists() else None, night=self.read("night").strip(),
                    override=self.read("override").strip())

    def taps(self):
        """`(activity, x, y)` of every tap the phone received."""
        return [(name, int(x), int(y)) for name, x, y in (line.split() for line in self.read("taps").splitlines())]

    def monkey_runs(self):
        """True while a step is being sent."""
        try:
            os.kill(int(self.read("monkey")), 0)
            return True
        except (ValueError, OSError):
            return False

    def left_over(self):
        """The files Strata left in the phone's temporary folder."""
        return sorted(path.name for path in (self.sim / "tmp").iterdir())

    def unplug(self):
        os.unlink(str(self.sim / "connected"))

    def plug_in(self):
        self.write("connected", "")

    # -- Strata ---------------------------------------------------------------------------------

    def recipe(self, **fields):
        """The path of a recipe file with these fields: small bursts, no pause."""
        path = self.home / "recipe.json"
        path.write_text(json.dumps(dict({"burst": 2, "throttleMs": 0, "mix": {"scroll": 1}, "noTap": True, "stressorOrder": "each"}, **fields)))
        return str(path)

    def environment(self):
        dropped = ("ANDROID_HOME", "ANDROID_SDK_ROOT", "SIM_COST")
        kept = {key: value for key, value in os.environ.items() if key not in dropped}
        kept.update(SIM=str(self.sim), SIM_HERE=str(HERE), SIM_PYTHON=sys.executable, HOME=str(self.home), PYTHONIOENCODING="utf-8",
                    PATH=os.pathsep.join([str(self.sim / "bin"), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
        return dict(kept, SIM_COST="1") if self.cost else kept

    def start(self, *arguments, program=None, **options):
        """Start one Strata command as a program of its own; `program` is another entry point than `strata.py` here."""
        return subprocess.Popen([sys.executable, str(program or HERE / "strata.py")] + list(arguments), cwd=str(self.home),
                                env=self.environment(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, **options)

    def strata(self, *arguments, timeout=60, program=None):
        """`(exit code, standard output, standard error)` of one command that ended."""
        return self.finish(self.start(*arguments, program=program), timeout)

    @staticmethod
    def finish(process, timeout=60):
        try:
            out, err = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            out, err = process.communicate()
            raise AssertionError("it did not end within %g s:\n%s\n%s" % (timeout, out.decode(), err.decode()))
        return process.returncode, out.decode("utf-8"), err.decode("utf-8")

    def run_folder(self):
        return max(path for path in self.runs.iterdir() if path.is_dir())

    def results(self):
        return json.loads((self.run_folder() / "results.json").read_text(encoding="utf-8"))

    def events(self):
        """The events of the newest run so far; `[]` before there is one."""
        try:
            text = (self.run_folder() / "events.ndjson").read_text(encoding="utf-8")
        except (OSError, ValueError):
            return []
        return [json.loads(line) for line in text.splitlines(True) if line.endswith("\n")]

    def pending(self):
        """The changes Strata's journal still lists, by key."""
        return {entry["key"]: entry for path in (self.home / ".strata" / "journal").glob("*.json")
                for entry in json.loads(path.read_text(encoding="utf-8"))["entries"]}

    def wait_for(self, condition, seconds=45.0):
        limit = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > limit:
                raise AssertionError("it did not happen within %g s" % seconds)
            time.sleep(0.02)
