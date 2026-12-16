"""Summarise JUnit XML newer than a stamp file, minus known failures.
Usage: python junit-summary.py <results-dir> <stamp-file> <known-failures.md>
Prints markdown; exits 1 when a failure is not in the known list."""
import glob, os, re, sys
import xml.etree.ElementTree as ET

def known(path):
    out = set()
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8"):
        m = re.match(r"-\s*(\S+)\s*\|\s*(.+?)\s*$", line)
        if m:
            out.add((m.group(1), clean(m.group(2))))
    return out

def clean(name):  # parameterised suffixes like "[jvm]" differ between runs
    return re.sub(r"\[[^\]]*\]$", "", name).strip()

def relabel(first, passed):
    left = 0
    for line in open(first, encoding="utf-8", errors="replace").read().splitlines():
        test = line.split("NEW FAILURE: ", 1)[1].strip() if "NEW FAILURE: " in line else None
        if test in passed:
            line = f"  - FLAKY (failed in the run, passed when rerun alone): {test}"
        elif test:
            left += 1
        print(line)
    return 1 if left else 0

def main(results, stamp, known_path, first=None):
    since = os.path.getmtime(stamp)
    ok = set(known(known_path))
    runs = fails = skips = 0
    new, old, passed, failed = [], [], set(), set()
    for f in glob.glob(os.path.join(results, "*.xml")):
        if os.path.getmtime(f) < since:
            continue
        for case in ET.parse(f).getroot().iter("testcase"):
            runs += 1
            cls = case.get("classname", "").rsplit(".", 1)[-1]
            name = case.get("name", "")
            if case.find("skipped") is not None:
                skips += 1
            elif case.find("failure") is not None or case.find("error") is not None:
                fails += 1
                failed.add(f"{cls} | {name}")
                (old if (cls, clean(name)) in ok else new).append(f"{cls} | {name}")
            else:
                passed.add(f"{cls} | {name}")
    if first:
        return relabel(first, passed - failed)  # the same name passing in one class and failing in another is no pass
    print(f"- tests: {runs} run, {runs - fails - skips} passed, {fails} failed, {skips} skipped")
    if runs == 0:
        print("- tests: NO RESULTS (compile error? see the Gradle log)")
        return 1
    for t in old:
        print(f"  - known failure: {t}")
    for t in new:
        print(f"  - NEW FAILURE: {t}")
    return 1 if new else 0

def selftest():
    import tempfile
    d = tempfile.mkdtemp()
    open(os.path.join(d, "k.md"), "w").write("- FooTest | bar works\n")
    stamp = os.path.join(d, "s"); open(stamp, "w").close()
    open(os.path.join(d, "r.xml"), "w").write(
        '<testsuite><testcase classname="a.FooTest" name="bar works[jvm]"><failure/></testcase>'
        '<testcase classname="a.FooTest" name="ok"/></testsuite>')
    assert main(d, stamp, os.path.join(d, "k.md")) == 0
    open(os.path.join(d, "r2.xml"), "w").write(
        '<testsuite><testcase classname="a.BazTest" name="new"><error/></testcase></testsuite>')
    assert main(d, stamp, os.path.join(d, "k.md")) == 1
    import contextlib, io
    first = os.path.join(d, "first.md")
    open(first, "w", encoding="utf-8").write(
        "- tests: 3 run, 1 passed, 2 failed, 0 skipped\n  - NEW FAILURE: BazTest | new\n  - NEW FAILURE: QuxTest | racy\n")
    open(os.path.join(d, "r3.xml"), "w").write('<testsuite><testcase classname="a.QuxTest" name="racy"/></testsuite>')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert main(d, stamp, os.path.join(d, "k.md"), first) == 1  # BazTest failed again
    assert out.getvalue().count("FLAKY") == 1 and "passed when rerun alone): QuxTest | racy" in out.getvalue()
    assert "NEW FAILURE: BazTest | new" in out.getvalue() and "- tests: 3 run" in out.getvalue()
    open(first, "w", encoding="utf-8").write("  - NEW FAILURE: QuxTest | racy\n")
    with contextlib.redirect_stdout(io.StringIO()):
        assert main(d, stamp, os.path.join(d, "k.md"), first) == 0
    open(first, "w", encoding="utf-8").write("  - NEW FAILURE: GoneTest | never rerun\n")
    with contextlib.redirect_stdout(io.StringIO()):
        assert main(d, stamp, os.path.join(d, "k.md"), first) == 1  # no rerun result: still a failure
    open(first, "w", encoding="utf-8").write("  - NEW FAILURE: QuxTest | racy\n")
    open(os.path.join(d, "r4.xml"), "w").write('<testsuite><testcase classname="b.QuxTest" name="racy"><failure/></testcase></testsuite>')
    with contextlib.redirect_stdout(io.StringIO()):
        assert main(d, stamp, os.path.join(d, "k.md"), first) == 1  # passed in a.QuxTest, failed in b.QuxTest
    print("selftest ok")

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        sys.exit(main(*sys.argv[1:5]))
