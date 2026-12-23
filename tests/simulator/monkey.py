"""The simulated `monkey -p <package> -f <script> --throttle <ms> -v 1`: it does what $SIM/actions.json says a tap does."""
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import time

SIM, COST = os.environ["SIM"], bool(os.environ.get("SIM_COST"))
APP = "com.example.app"
BEGIN = "type= raw events\ncount= 1\nspeed= 1.0\nstart data >>\n"


def path(name):
    return os.path.join(SIM, name)


def read(name):
    with open(path(name), encoding="utf-8") as handle:
        return handle.read()


def write(name, text):
    with open(path(name), "w", encoding="utf-8") as handle:
        handle.write(text)


def say(level, tag, message, pid=None):
    """One line of the device log, from the app's process unless `pid` says whose."""
    now = datetime.datetime.now().strftime("%m-%d %H:%M:%S.%f")[:-3]
    pid = pid or int(read("pid"))
    with open(path("log"), "a", encoding="utf-8") as log:
        log.write("%s %5d %5d %s %s: %s\n" % (now, pid, pid, level, tag, message))


def front():
    shown = read("front").strip()
    return read("stack").split()[-1] if shown == "app" else shown


def show(activity):
    write("stack", read("stack") + "%s/%s.%s\n" % (APP, APP, activity))
    say("I", "ActivityTaskManager", "START u0 {cmp=%s/.%s} from uid 10200" % (APP, activity), pid=900)
    say("I", "ActivityTaskManager", "Displayed %s/.%s: +180ms" % (APP, activity), pid=900)


def tap(x, y):
    """What the tap does; the text of a crash when it ends the app, else None."""
    here = front().rsplit(".", 1)[-1]
    with open(path("taps"), "a", encoding="utf-8") as handle:
        handle.write("%s %d %d\n" % (here, x, y))
    for left, top, right, bottom, action in json.loads(read("actions.json")).get(here, []):
        if not (left <= x <= right and top <= y <= bottom):
            continue
        kind, _, value = action.partition(":")
        if kind == "open":
            show(value)
        elif kind == "leave":  # another app comes to the front
            write("front", value + "\n")
            package, activity = value.split("/")
            say("I", "ActivityTaskManager", "Displayed %s/%s: +90ms" % (package, activity), pid=900)
        elif kind == "say":
            say("I", "okhttp.OkHttpClient", value)
        elif kind == "crash":
            for text in ("FATAL EXCEPTION: main", "Process: %s, PID: %s" % (APP, read("pid").strip()), "java.lang.IllegalStateException: " + value,
                         "\tat %s.ui.%s.onClick(%s.kt:42)" % (APP, here, here), "\tat android.view.View.performClick(View.java:7506)"):
                say("E", "AndroidRuntime", text)
            return "java.lang.IllegalStateException"
        return None
    return None


def main():
    options = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    throttle = int(options["--throttle"]) / 1000.0
    try:
        with open(options["-f"], encoding="utf-8") as handle:
            script = handle.read()
    except OSError as error:
        print("** Error: %s" % error)
        return 1
    if not script.startswith(BEGIN):
        print("** Error: not a script of raw events")
        return 1
    write("monkey", str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *_: os._exit(143))  # as `pkill` ends it: no last lines
    time.sleep(0.5 if COST else float(read("monkey_takes")))
    print(":Monkey: seed=1 count=1\n:AllowPackage: %s" % APP)
    injected = 0
    for line in script[len(BEGIN):].splitlines():
        kind, numbers = line.split("(", 1)[0], [int(n) for n in re.findall(r"-?\d+", line)]
        if COST:
            time.sleep(throttle)
        if kind == "RunCmd":
            subprocess.call(line[len("RunCmd("):-1], shell=True)
            injected += 1
        elif kind in ("Tap", "PressAndHold"):
            injected += 2
            crash = tap(numbers[0], numbers[1])
            if crash:
                sys.stdout.flush()
                print("// CRASH: %s (pid %s)\n// Short Msg: %s" % (APP, read("pid").strip(), crash), file=sys.stderr, flush=True)  # as the real one
                print("** Monkey aborted due to error.\nEvents injected: %d" % injected)
                os.unlink(path("pid"))
                write("stack", "")
                write("front", "com.android.launcher/.Home\n")
                return 1
        elif kind == "DispatchPress":
            injected += 2
            stack = read("stack").split()[:-1]
            write("stack", "".join(name + "\n" for name in stack))
            if not stack:
                write("front", "com.android.launcher/.Home\n")
        else:
            injected += numbers[-1] + 2 if kind == "Drag" else 14
    write("settings/system/accelerometer_rotation", "1\n")  # the real one turns auto-rotate on when it ends, and the screen upright
    write("settings/system/accelerometer_rotation_inner", "1\n")  # as a Xiaomi with Android 17 does
    write("settings/system/user_rotation", "0\n")
    print("Events injected: %d\n## Network stats: elapsed time=1ms\n// Monkey finished" % injected)
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    try:
        os.unlink(path("monkey"))
    except OSError:
        pass
    sys.exit(code)
