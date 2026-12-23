"""The simulated `adb`. A command for the device runs in this computer's `sh`, with the simulated tools on its PATH, so
the shell text Strata sends is run and not compared. The device is gone while $SIM/connected does not exist."""
import os
import subprocess
import sys
import threading
import time

SIM = os.environ["SIM"]
CONNECTED = os.path.join(SIM, "connected")
SERIAL = "sim-1"


def on_the_device(text):
    return text.replace("/data/local/tmp", os.path.join(SIM, "tmp")).replace("/proc/sys/kernel/random/boot_id", os.path.join(SIM, "boot_id"))


def lost(child=None):
    sys.stderr.write("adb: error: closed\n" if child else "error: device '%s' not found\n" % SERIAL)
    sys.stderr.flush()
    if child:
        child.kill()
    os._exit(1)


def follow_the_log(since):
    """`logcat -T <time>`: the lines from then on, and new ones as they come."""
    with open(os.path.join(SIM, "log"), encoding="utf-8") as log:
        while True:
            line = log.readline()
            if line and line[:18] >= since:
                sys.stdout.write(line)
            elif not line:
                sys.stdout.flush()
                if not os.path.exists(CONNECTED) or os.getppid() == 1:
                    lost()
                time.sleep(0.03)


def main(arguments):
    if arguments[0] == "start-server":
        return 0
    if arguments[0] == "devices":
        print("List of devices attached")
        if os.path.exists(CONNECTED):
            print("%s                  device usb:1-1 product:sim model:Simulator device:sim transport_id:1" % SERIAL)
        return 0
    service, rest = arguments[2], arguments[3:]
    if not os.path.exists(CONNECTED):
        lost()
    if service == "emu":
        print("OK")
        return 0
    environment = dict(os.environ, PATH=os.path.join(SIM, "bin") + os.pathsep + "/usr/bin:/bin:/usr/sbin:/sbin")
    if rest and rest[0].startswith("logcat -v threadtime -T "):
        follow_the_log(rest[0].split("'")[1])
    if rest and rest[0].startswith("logcat -d"):
        with open(os.path.join(SIM, "log"), encoding="utf-8") as log:
            sys.stdout.write("".join(log.readlines()[-2000:]))
        return 0
    if service == "exec-out" or rest != ["-T"]:
        return subprocess.call(["/bin/sh", "-c", on_the_device(" ".join(rest))], env=environment, stdin=subprocess.DEVNULL)
    child = subprocess.Popen(["/bin/sh"], env=environment, stdin=subprocess.PIPE)

    def watch():
        while os.path.exists(CONNECTED) and child.poll() is None:
            time.sleep(0.03)
        if child.poll() is None:
            lost(child)
        os._exit(child.returncode)
    threading.Thread(target=watch, daemon=True).start()
    try:
        for line in sys.stdin:
            child.stdin.write(on_the_device(line).encode("utf-8"))
            child.stdin.flush()
        child.stdin.close()
    except OSError:
        pass
    return child.wait()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
