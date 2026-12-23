# One place for what differs between repositories. Every agent script sources this file.
PROJECT="strata"                    # part of the folder name; usage.py finds Claude Code logs by it
STATE_BRANCH="main"                     # agent state (STATE.md, tasks/, guides) lives on this branch
PROTECTED_BRANCHES="main"               # agents never commit or merge here without a yes (space-separated)
BUILD_CMD=""                            # e.g. "npm run build" or "./gradlew assemble"; empty = skip
TEST_CMD="python3 -m unittest discover -s tests -t ."   # the full test suite
TEST_SOME_CMD="python3 -m unittest discover -s tests -t . -k"                     # runs only named tests when names are appended: "./gradlew test --tests", "npx vitest run", "pytest"; empty = no flaky rerun, builders run TEST_CMD
# SCAN_CMD: security scan, non-zero on a finding. Give it its own time limit and a baseline file for accepted findings: a new advisory on an old library also turns it RED.
SCAN_CMD=""                             # e.g. "npm audit --omit=dev --audit-level=high" or "semgrep scan --error" (neither limits its total time: wrap it); empty = the receipt says none ran
SPEED_CMD=""                            # checks the speed targets in AGENTS.md, non-zero when one is missed, with its own time limit; count work (queries, bytes) or leave a wide margin in seconds; empty = the receipt says none ran
TEST_RESULTS=""                      # JUnit XML folder for counts and known failures; empty = exit code only
MIGRATION_DIRS=""                       # folders whose existing files must never change (applied migrations); empty = skip
REAL_TARGET="a phone or emulator over adb"                          # what the product runs against for real, in a few words: "a phone over adb", "the staging server", "the deployed page in a browser"
# REAL_RUN_CMD: the one small run on REAL_TARGET that agents may start by themselves; filling it in is the product owner's standing yes for exactly this text, and real-run.sh always runs the line as it stands on the state branch (as pushed to origin, when the clone has a remote), never a branch's own.
# It must be safe by construction: it cannot change production data, reach real users or spend money; it has its own time limit; it leaves the target as it found it; it exits non-zero when what a user would see is wrong. Its limits are in the command text itself: a script of the repository that it calls is the branch's own version.
# Empty = a person runs the product and records it (scripts/agent/real-run.sh --record).
REAL_RUN_CMD=""
SECRET_PATTERN='-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36}|xox[abprs]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9_-]{20,}'

for venv_bin in "$PWD/.venv/bin" "$PWD/.venv/Scripts"; do [ -d "$venv_bin" ] && PATH="$venv_bin:$PATH"; done
export PATH
