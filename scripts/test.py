"""Every test, several at a time: `python3 scripts/test.py [module or class ...]`, for example `tests.test_adb`.

Each part runs in a process of its own, so one that hangs or crashes is one failed part. The slow modules are split by class.
`python3 -m unittest discover -s tests -t .` runs the same tests one after the other.
"""
import concurrent.futures
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPLIT = ("test_bursts", "test_cli", "test_launch", "test_observe", "test_redact", "test_replay", "test_runner", "test_web", "test_web_page")
LIMIT_S = 180


def parts(module):
    """The parts a module is run in; a class or a test is one part."""
    file = ROOT / (module.replace(".", "/") + ".py")
    if not file.is_file():
        return [module]
    text = file.read_text(encoding="utf-8")
    if module.endswith("test_e2e"):  # each scenario is a program of its own that mostly waits
        return ["%s.EndToEndTest.%s" % (module, name) for name in re.findall(r"^    def (test_\w+)", text, re.M)]
    if module.split(".")[-1] not in SPLIT:
        return [module]
    return ["%s.%s" % (module, name) for name in re.findall(r"^class (\w*Test)\(", text, re.M)]


def run(part):
    began = time.monotonic()
    try:
        done = subprocess.run([sys.executable, "-W", "ignore::ResourceWarning", "-m", "unittest", part], cwd=str(ROOT),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=LIMIT_S)
        output, code = done.stdout.decode("utf-8", "replace"), done.returncode
    except subprocess.TimeoutExpired as stuck:
        output, code = (stuck.stdout or b"").decode("utf-8", "replace") + "\nstopped after %d s" % LIMIT_S, 1
    ran, skipped = re.search(r"^Ran (\d+) test", output, re.M), re.search(r"skipped=(\d+)", output)
    return part, code, int(ran[1]) if ran else 0, int(skipped[1]) if skipped else 0, time.monotonic() - began, output


def main(chosen):
    modules = ["tests." + path.stem for path in sorted((ROOT / "tests").glob("test_*.py"))]
    wanted = [part for module in chosen or modules for part in parts(module)]
    began = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max(2, (os.cpu_count() or 4) - 2)) as pool:
        results = list(pool.map(run, wanted))
    failed = [result for result in results if result[1] or not result[2]]  # a part that ran no test is no pass
    for part, code, _, _, _, output in failed:
        print("=" * 20, part, "exit", code, "\n" + output)
    print("%s: %d tests in %d parts, %d skipped, %d failed parts, %.0f s (slowest: %s)" % (
        "FAILED" if failed else "OK", sum(r[2] for r in results), len(results), sum(r[3] for r in results), len(failed),
        time.monotonic() - began, ", ".join("%s %.0f s" % (r[0][6:], r[4]) for r in sorted(results, key=lambda r: -r[4])[:3])))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
