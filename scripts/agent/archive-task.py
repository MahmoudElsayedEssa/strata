"""Move the Contracts and Progress Log lines of merged steps out of a task file, so agents stop re-reading them.

Usage: python3 scripts/agent/archive-task.py tasks/T-NNN-<name>.md [--keep-log N] [--block HEADING]... [--handoff] [--dry-run] [--check]
Moved to tasks/archive/<same file name> (appended; nothing is deleted):
- every "#### Step <id>" block under "## Contract" whose branch tip <task>--s<id> was merged into HEAD
  (it is the second parent of a merge on HEAD's first-parent line; "7c-2" is branch s7c2; a
  "#### Step 7e, round 3 Contract" block goes with 7e; a branch just cut, or with commits since its merge, is not merged),
- every block whose heading is a --block text or starts with it as whole words ("### Step 5",
  "#### Cleanup steps 7z1 to 7z12"): for group headings, when the lead knows every step in them is merged.
  A named block that holds a "#### Step <id>" not yet merged stays; only its merged steps move,
- all but the last N entries of "## Progress Log" (default 20).
- with --handoff: every "## Handoff" entry that starts "- Step <id>" or "- <date> Step <id>" for a merged step
  (a builder's report, "done, waits for review"). An entry stays when its first words say "leftover", or when
  it names a step whose Contract stays ("For 7s/7t: ..."): the next builder still needs it.
The rest of the Handoff is not touched: which of its items are still open is a judgement, not a rule.
Run it on the task branch when no step is in flight (a step branch cut earlier still carries the old file).
It refuses a task file with uncommitted changes: another agent may be writing it.
"""
import argparse
import datetime
import os
import pathlib
import re
import subprocess
import sys

STEP_ID = r"(\d+[a-z]*\d*(?:-\d+)?)\b"
STEP_HEADING = re.compile("#### Step " + STEP_ID)
HANDOFF_ENTRY = re.compile(r"- (?:\d{4}-\d\d-\d\d )?Step " + STEP_ID)
POINTER = "Contracts, Progress Log lines and Handoff entries of merged steps are in `{}` (moved by `scripts/agent/archive-task.py`); search there by step name."


def level(line):
    match = re.match(r"(#+) ", line)
    return len(match.group(1)) if match else 0


def section(lines, name):
    """Line range [start, end) of the '## <name>' section, or None."""
    start = next((i for i, line in enumerate(lines) if line.startswith("## " + name)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if level(lines[i]) in (1, 2)), len(lines))
    return start, end


def names(heading, block):
    heading, block = heading.rstrip(), block.rstrip()
    return heading == block or (heading.startswith(block) and heading[len(block)] in " :,(")


def split(text, is_merged, blocks=(), keep_log=20, handoff=False):
    """(kept lines, moved Contract lines, moved Log lines, moved Handoff lines). Every input line lands in exactly one."""
    lines = text.split("\n")
    drop = set()
    contract = section(lines, "Contract")
    if contract:
        i = contract[0] + 1
        while i < contract[1]:
            depth = level(lines[i])
            step = STEP_HEADING.match(lines[i])
            if not depth:
                i += 1
                continue
            end = next((j for j in range(i + 1, contract[1]) if 0 < level(lines[j]) <= depth), contract[1])
            inside = [STEP_HEADING.match(line) for line in lines[i + 1:end]]
            named = any(names(lines[i], block) for block in blocks) and all(
                is_merged(child.group(1).replace("-", "")) for child in inside if child)
            if named or (step and is_merged(step.group(1).replace("-", ""))):
                drop.update(range(i, end))
                i = end
            else:
                i += 1
    old_log = set()
    log = section(lines, "Progress Log")
    if log:
        starts = [i for i in range(log[0] + 1, log[1]) if lines[i].startswith("- ")]
        if len(starts) > keep_log:
            old_log.update(range(starts[0], starts[len(starts) - keep_log] if keep_log else log[1]))
    done = set()
    notes = section(lines, "Handoff") if handoff else None
    if notes:
        open_steps = [match.group(1) for i, line in enumerate(lines) if i not in drop for match in [STEP_HEADING.match(line)] if match]
        names_open = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(step) for step in open_steps) + r")(?![\w-])") if open_steps else None
        starts = [i for i in range(notes[0] + 1, notes[1]) if lines[i].startswith("- ")] + [notes[1]]
        for i, end in zip(starts, starts[1:]):
            while end > i + 1 and not lines[end - 1].strip():
                end -= 1
            entry, body = HANDOFF_ENTRY.match(lines[i]), "\n".join(lines[i:end])
            if entry and is_merged(entry.group(1).replace("-", "")) and "leftover" not in lines[i][:100].lower() \
                    and not (names_open and names_open.search(body)):
                done.update(range(i, end))
    gone = drop | old_log | done
    kept = [line for i, line in enumerate(lines) if i not in gone]
    return kept, [lines[i] for i in sorted(drop)], [lines[i] for i in sorted(old_log)], [lines[i] for i in sorted(done)]


def with_pointer(kept, archive_name):
    pointer = POINTER.format(archive_name)
    if pointer in kept:
        return kept
    at = next((i for i, line in enumerate(kept) if line.startswith("## Contract")), None)
    return kept if at is None else kept[: at + 1] + ["", pointer] + kept[at + 1:]


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="ignore")


def size(lines):
    return sum(len(line.encode("utf-8")) + 1 for line in lines)


def check():
    text = "\n".join([
        "# T", "## Contract", "intro", "### Step 3 (old)", "old", "### Step 7", "shared names",
        "#### Step 7a: x", "a1", "#### Step 7c-2 (leftovers)", "c1", "#### Step 7e, round 3 Contract", "e1",
        "#### Step 7s: page", "s1", "#### Cleanup steps 7z1 to 7z2", "z", "#### Cleanup steps 7z13 to 7z22", "zz",
        "## Progress Log (append-only)",
        "- one", "  more", "- two", "- three", "## Handoff", "- keep",
        "- 2026-01-02 Step 7a round 2 (builder): did it", "  second line", "",
        "- Step 7c-2 done, waits for review. For 7s/7t: the shape is decided", "- Step 7e review leftovers: (a) open",
        "- Step 7s done, waits for review", "- Step 7e done on its branch",
    ])
    assert split(text, {"7a", "7c2", "7e"}.__contains__, handoff=True)[3] == [
        "- 2026-01-02 Step 7a round 2 (builder): did it", "  second line", "- Step 7e done on its branch"]
    kept, contracts, log, notes = split(text, {"7a", "7c2", "7e"}.__contains__, blocks=["### Step 3", "### Step 7", "#### Cleanup steps 7z1"], keep_log=2)
    assert contracts == ["### Step 3 (old)", "old", "#### Step 7a: x", "a1", "#### Step 7c-2 (leftovers)", "c1",
                         "#### Step 7e, round 3 Contract", "e1", "#### Cleanup steps 7z1 to 7z2", "z"], contracts
    assert log == ["- one", "  more"], log
    assert notes == [], "the Handoff moves only with handoff=True"
    assert "#### Step 7s: page" in kept and "shared names" in kept and "- keep" in kept and "- three" in kept
    assert "#### Cleanup steps 7z13 to 7z22" in kept, "a --block text matches whole words, and '### Step 7' holds 7s"
    assert split(text, lambda step: False, keep_log=0)[2] == ["- one", "  more", "- two", "- three"]
    assert names("### Step 5 (input)\r", "### Step 5 ") and not names("#### Step 7z13", "#### Step 7z1")
    assert sorted(kept + contracts + log) == sorted(text.split("\n"))
    everything = split(text, {"7a", "7c2", "7e"}.__contains__, handoff=True)
    assert sorted(sum(everything, [])) == sorted(text.split("\n"))
    again = with_pointer(with_pointer(kept, "tasks/archive/t.md"), "tasks/archive/t.md")
    assert again.count(POINTER.format("tasks/archive/t.md")) == 1 and again[1] == "## Contract"
    assert split("# no sections", lambda step: True, handoff=True) == (["# no sections"], [], [], [])
    print("archive-task self-check passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("task_file", nargs="?")
    parser.add_argument("--keep-log", type=int, default=20, help="Progress Log entries that stay (0 moves all)")
    parser.add_argument("--block", action="append", default=[], help="start of a heading whose whole block moves")
    parser.add_argument("--handoff", action="store_true", help="also move Handoff entries of merged steps")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true", help="run the self-check and exit")
    args = parser.parse_args()
    if args.check:
        return check()
    if not args.task_file:
        parser.error("task_file is required")
    if args.keep_log < 0:
        parser.error("--keep-log must be 0 or more")
    path = pathlib.Path(args.task_file)
    task = re.match(r"T-\d+", path.name)
    if not task:
        sys.exit(f"{path.name}: not a task file (T-NNN-<name>.md)")
    if not args.dry_run and git("status", "--porcelain", "--", str(path)).stdout.strip():
        sys.exit(f"{path}: has uncommitted changes; commit them first (another agent may be writing it)")

    merges = git("log", "--first-parent", "--merges", "--format=%P", "HEAD").stdout.splitlines()
    merged_tips = {parent for line in merges for parent in line.split()[1:]}

    def is_merged(step):
        """The branch tip itself was merged. A branch just cut (also from another step's tip) or reused since is not."""
        tip = git("rev-parse", "--verify", "--quiet", f"{task.group(0)}--s{step}").stdout.strip()
        return tip in merged_tips

    with open(path, encoding="utf-8", newline="") as file:  # newline="": line ends stay as they are, on Windows too
        text = file.read()
    kept, contracts, log, notes = split(text, is_merged, args.block, args.keep_log, args.handoff)
    archive = path.parent / "archive" / path.name
    kept = with_pointer(kept, archive.as_posix()) if contracts or log or notes else kept
    print(f"{path}: {len(text.encode('utf-8')):,} bytes now, {size(kept) - 1:,} after")
    print(f"  Contract blocks moved: {sum(1 for line in contracts if level(line))} ({size(contracts):,} bytes)")
    print(f"  Progress Log entries moved: {sum(1 for line in log if line.startswith('- '))} ({size(log):,} bytes)")
    print(f"  Handoff entries moved: {sum(1 for line in notes if line.startswith('- '))} ({size(notes):,} bytes)")
    stay = [line[:70] for line in kept if level(line) == 4]
    print(f"  '####' blocks that stay ({len(stay)}):" + "".join(f"\n    {line}" for line in stay))
    if args.dry_run or not (contracts or log or notes):
        return
    head = git("rev-parse", "--short", "HEAD").stdout.strip()
    moved = [f"## Archived {datetime.date.today().isoformat()} at {head}", ""]
    moved += (["### Contracts of merged steps", ""] + contracts + [""] if contracts else [])
    moved += (["### Progress Log (older entries)", ""] + log + [""] if log else [])
    moved += (["### Handoff entries of merged steps", ""] + notes + [""] if notes else [])
    archive.parent.mkdir(exist_ok=True)
    with open(archive, "a", encoding="utf-8", newline="") as file:
        file.write(("" if archive.stat().st_size else f"# Archive of {path.name}\n\n") + "\n".join(moved) + "\n")
    temp = path.with_suffix(".md.tmp")
    with open(temp, "w", encoding="utf-8", newline="") as file:
        file.write("\n".join(kept))
    os.replace(temp, path)
    print(f"  written: {path} and {archive}")


if __name__ == "__main__":
    main()
