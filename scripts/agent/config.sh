# One place for what differs between repositories. Every agent script sources this file.
PROJECT="strata"                    # part of the folder name; usage.py finds Claude Code logs by it
STATE_BRANCH="main"                     # agent state (STATE.md, tasks/, guides) lives on this branch
PROTECTED_BRANCHES="main"               # agents never commit or merge here without a yes (space-separated)
BUILD_CMD=""                            # e.g. "npm run build" or "./gradlew assemble"; empty = skip
TEST_CMD="python3 -m unittest discover -s tests -t ."   # the full test suite
TEST_SOME_CMD="python3 -m unittest discover -s tests -t . -k"                     # runs only named tests when names are appended: "./gradlew test --tests", "npx vitest run", "pytest"; empty = no flaky rerun, builders run TEST_CMD
TEST_RESULTS=""                      # JUnit XML folder for counts and known failures; empty = exit code only
MIGRATION_DIRS=""                       # folders whose existing files must never change (applied migrations); empty = skip
SECRET_PATTERN='-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36}|xox[abprs]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9_-]{20,}'

for venv_bin in "$PWD/.venv/bin" "$PWD/.venv/Scripts"; do [ -d "$venv_bin" ] && PATH="$venv_bin:$PATH"; done
export PATH
