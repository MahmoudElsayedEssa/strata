#!/bin/sh
# Self-check of gate.sh with a fake test command that writes JUnit XML (scenario in $FAKE):
#   green; real failure RED; fails in the run and passes alone -> FLAKY, GREEN, not remembered
#   more than 3 failed classes -> RED, nothing rerun; unfinished run (exit 1, no failed test) -> RED
#   security scan and speed check: NOT RUN when not set up; RED when one fails or is missing; the scan's output stays out
#   of the receipt, and it runs again on a remembered tree; a dry run is never GREEN
#   the shared part of the list of what blocks a step is in its four homes
#   a secret in a new untracked file -> RED, and the receipt does not print it
#   a GREEN run on a clean tree is remembered: not run again on the same tree, run again on a new one
#   test lock: waits for a live holder then runs; takes over a dead pid; RED at the wait limit; gone after GREEN and RED
#   real run: no record -> NOT PROVEN on the receipt; a passing run is shown with what changed since; a failing one as FAILED
#   real run: empty REAL_TARGET; unknown argument; a command that differs from the state branch's; a record on another branch; newest record wins
# Usage: sh scripts/agent/gate-selftest.sh
# It works in a new folder under the system temp folder and leaves it there (a few KB): no recursive deletes.
set -u
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d) && cd "$t" || exit 2
git init -q -b base . && git config user.email selftest@example.invalid && git config user.name selftest && git config core.autocrlf false
mkdir -p scripts/agent docs
cp "$here/gate.sh" "$here/junit-summary.py" "$here/tree-hash.sh" "$here/test-lock.sh" "$here/config.sh" "$here/real-run.sh" scripts/agent/
: >scripts/agent/root-files.txt
echo '# Known failures' >docs/known-failures.md
echo 'build/' >.gitignore
git config agent.stateBranch base
cat >>scripts/agent/config.sh <<'EOF2'
TEST_CMD="sh fake-test.sh"; TEST_SOME_CMD="sh fake-test.sh --only"; TEST_RESULTS="build/results"
[ -z "${FAKE_SCAN:-}" ] || { SCAN_CMD="$FAKE_SCAN"; SPEED_CMD="${FAKE_SPEED:-true}"; }
STATE_BRANCH="base"; REAL_TARGET="a fake target"; REAL_RUN_CMD="sh fake-real.sh"
EOF2
cat >fake-test.sh <<'EOF2'
out=build/results; mkdir -p "$out"
xml() { printf '<testsuite><testcase classname="a.%s" name="works">%s</testcase></testsuite>' "$1" "$2" >"$out/TEST-$1.xml"; }
if [ "${1:-}" = --only ]; then : >build/.fake-rerun
  case "$FAKE" in flaky) xml "$2" '' ;; *) xml "$2" '<failure/>' ;; esac; exit 1
fi
rm -f "$out"/*.xml build/.fake-rerun; : >build/.fake-run
case "$FAKE" in
  many) for c in A B C D; do xml "${c}Test" '<failure/>'; done; exit 1 ;;
  pass) xml FooTest ''; xml BarTest '' ;;
  unfinished) xml FooTest ''; xml BarTest ''; exit 1 ;;
  *) xml FooTest '<failure/>'; xml BarTest ''; exit 1 ;;
esac
EOF2
git add -A && git commit -q -m base && git checkout -q -b step
echo 'step' >step.txt && git add -A && git commit -q -m step
mkdir -p build
bad=0
oops() { echo "gate self-check FAILED ($1)"; bad=1; }
lock=$t/.git/agent-gate-lock
proofs=$t/.git/agent-gate-proofs
release() { rm -f "$lock/pid" "$lock/worktree"; rmdir "$lock"; }
hold() { mkdir "$lock" && echo "$1" >"$lock/pid" && echo other-worktree >"$lock/worktree"; } # hold <pid>
check() { # check <scenario> <gate exit code> <text the receipt must hold> <text it must not hold>
  rm -f build/.fake-run
  FAKE=$1 sh scripts/agent/gate.sh base >"build/selftest-$1.log" 2>&1
  got=$?
  [ "$got" = "$2" ] || oops "$1: exit $got, expected $2"
  grep -qF -- "$3" build/agent-receipt.md || oops "$1: the receipt lacks '$3'"
  if grep -qF -- "$4" build/agent-receipt.md; then oops "$1: the receipt holds '$4'"; fi
  if [ -d "$lock" ]; then oops "$1: the test lock was left behind"; release; fi
}
GATE_LOCK_POLL_SECS=1; GATE_LOCK_WAIT_SECS=60; export GATE_LOCK_POLL_SECS GATE_LOCK_WAIT_SECS

# Clean tree: a FLAKY run is GREEN and is not remembered; failures and unfinished runs are RED.
check flaky 0 'FLAKY (failed in the run, passed when rerun alone): FooTest | works' 'NEW FAILURE'
grep -q 'RESULT: GREEN' build/agent-receipt.md || oops "flaky: the receipt is not GREEN"
[ -z "$(ls "$proofs" 2>/dev/null)" ] || oops "flaky: a proof was remembered"
check real 1 'NEW FAILURE: FooTest | works' 'FLAKY'
check many 1 'NEW FAILURE: DTest | works' 'FLAKY'
[ -f build/.fake-rerun ] && oops "many: 4 failed classes were rerun"
check unfinished 1 'it did not finish' 'RESULT: GREEN'

# Dirty tree (nothing is remembered): a secret in a new untracked file, then the test lock.
key="AKIA$(printf 'A%.0s' $(seq 16))"
echo "token=$key" >new-secret.txt
check pass 1 'no secret-looking strings: FAILED' "$key"
rm -f new-secret.txt
echo scratch >scratch.txt
sleep 120 & holder=$!
hold "$holder"
sh scripts/agent/gate.sh base --dry-run >/dev/null 2>&1 || oops "dry run: waited for or failed on a held lock"
rm -f build/.fake-run
FAKE=pass sh scripts/agent/gate.sh base >build/selftest-wait.log 2>&1 & gate=$!
for i in $(seq 1 15); do grep -q 'waiting for the test lock' build/selftest-wait.log && break; sleep 1; done
grep -q 'held by other-worktree' build/selftest-wait.log || oops "wait: the gate did not say which worktree it waits for"
sleep 2
[ -f build/.fake-run ] && oops "wait: the tests ran while another gate held the lock"
release; kill "$holder"
wait "$gate"; got=$?
[ "$got" = 0 ] || oops "wait: exit $got after the lock was released, expected 0"
[ -f build/.fake-run ] || oops "wait: the gate never ran the tests after the lock was released"
[ -d "$lock" ] && { oops "wait: the test lock was left behind"; release; }
(:) & dead=$!; wait "$dead"
hold "$dead"
check pass 0 'tests: 2 run, 2 passed' 'tests: NOT RUN'
grep -q 'taking it over' build/selftest-pass.log || oops "stale: the gate did not say it took the lock over"
sleep 120 & holder=$!
hold "$holder"
rm -f build/.fake-run
GATE_LOCK_WAIT_SECS=3 FAKE=pass sh scripts/agent/gate.sh base >build/selftest-limit.log 2>&1; got=$?
[ "$got" = 1 ] || oops "limit: exit $got, expected 1"
grep -q 'tests: NOT RUN, the test lock stayed with another gate' build/agent-receipt.md || oops "limit: the receipt lacks the NOT RUN line"
grep -q 'RESULT: RED' build/agent-receipt.md || oops "limit: the receipt is not RED"
[ -f build/.fake-run ] && oops "limit: the tests ran without the lock"
[ -d "$lock" ] || oops "limit: the gate removed a lock it does not own"
release; kill "$holder"
check real 1 'NEW FAILURE: FooTest | works' 'FLAKY' # after a RED run the lock is gone too

# Optional checks (dirty tree): not set up says so and stays GREEN; a failing one is RED and shows its output.
check pass 0 'security scan: NOT RUN, SCAN_CMD is empty' 'security scan: ok'
check pass 0 'speed check: NOT RUN, SPEED_CMD is empty' 'speed check: ok'
FAKE_SCAN='echo found-secret; exit 3'; export FAKE_SCAN
check pass 1 'security scan: FAILED, exit 3' 'found-secret'
FAKE_SCAN=no-such-scanner
check pass 1 'security scan: FAILED, exit 127' 'security scan: ok'
FAKE_SCAN=true; FAKE_SPEED='echo 90 queries, target 5; exit 1'; export FAKE_SPEED
check pass 1 '90 queries, target 5' 'speed check: ok'
FAKE_SPEED=true
check pass 0 'speed check: ok' 'NOT RUN'
check pass 0 'security scan: ok' 'NOT RUN'
sh scripts/agent/gate.sh base --dry-run >/dev/null 2>&1
grep -q 'RESULT: DRY RUN' build/agent-receipt.md || oops "dry run: the receipt does not say DRY RUN"
grep -q 'RESULT: GREEN' build/agent-receipt.md && oops "dry run: the receipt is GREEN"
unset FAKE_SCAN FAKE_SPEED

# What blocks a step is written in four places; an agent that reads one must get the same rule as one that reads another.
for f in .claude/agents/reviewer.md docs/guides/review.md docs/autopilot.md .claude/workflows/step-pipeline.js; do
  grep -qF 'a safety or evidence risk, a security problem, possible data loss, a missed speed target' "$here/../../$f" || oops "blocking list: $f differs"
done

# Clean tree again: a GREEN run is remembered; the same tree is not tested again, a new tree is.
rm -f scratch.txt
check pass 0 'tests: 2 run, 2 passed' 'not run again'
[ -n "$(ls "$proofs" 2>/dev/null)" ] || oops "pass: no proof remembered"
check real 0 'not run again, already GREEN for this exact tree' 'NEW FAILURE'
grep -qF 'security scan: NOT RUN' build/agent-receipt.md || oops "remembered: the receipt does not say that no security scan ran"
FAKE_SCAN='exit 4' FAKE=pass sh scripts/agent/gate.sh base >build/selftest-rescan.log 2>&1 && oops "remembered: a failing scan did not turn a remembered tree RED"
grep -qF 'not run again' build/agent-receipt.md || oops "remembered: the tests ran again for the scan"
[ -f build/.fake-run ] && oops "the tests ran again for a tree already proved"
echo more >>step.txt && git add -A && git commit -q -m more
check real 1 'NEW FAILURE: FooTest | works' 'not run again'

# The real run is recorded for the clone and shown on every receipt; it never changes GREEN or RED.
grep -qF 'NOT PROVEN: no real run on a fake target' build/agent-receipt.md || oops "real run: a receipt with no record does not say NOT PROVEN"
rec=$t/.git/agent-real-runs
cp scripts/agent/config.sh build/config.bak
sed 's/^STATE_BRANCH="base"; REAL_TARGET=.*/STATE_BRANCH="base"; REAL_TARGET=""; REAL_RUN_CMD="sh fake-real.sh"/' build/config.bak >scripts/agent/config.sh
sh scripts/agent/real-run.sh --status 2>&1 | grep -qF 'not set up' || oops "real run: an empty REAL_TARGET does not say not set up"
cp build/config.bak scripts/agent/config.sh
echo 'exit ${REAL_FAKE:-0}' >fake-real.sh && git add -A && git commit -q -m real
sh scripts/agent/real-run.sh >build/selftest-real.log 2>&1 || oops "real run: a passing run exits non-zero"
check pass 0 'PASSED on a fake target' 'NOT PROVEN'
grep -qF 'nothing changed since' build/agent-receipt.md || oops "real run: the receipt does not say nothing changed since the run"
sh scripts/agent/gate.sh base --reuse 2>&1 | grep -qF 'real run now: PASSED on a fake target' || oops "reuse: the reused receipt does not print the real run now line"
n=$(wc -l <"$rec")
sh scripts/agent/real-run.sh --nonsense >build/selftest-arg.log 2>&1; got=$?
[ "$got" = 2 ] || oops "unknown argument: exit $got, expected 2"
[ "$(wc -l <"$rec")" = "$n" ] || oops "unknown argument: a record was written"
# A branch that changes the command, the state branch's name and a shell function still gets the state branch's command.
cat >>scripts/agent/config.sh <<'EOF2'
STATE_BRANCH="step"; REAL_RUN_CMD="touch build/evil"
printf() { command printf '%s' 'touch build/evil2'; }
EOF2
git add -A && git commit -q -m 'other command'
sh scripts/agent/real-run.sh >build/selftest-differs.log 2>&1 || oops "changed command: the state branch's run did not pass"
[ -f build/evil ] || [ -f build/evil2 ] && oops "changed command: this checkout's command ran"
tail -1 "$rec" | grep -qF 'sh fake-real.sh' || oops "changed command: the record does not hold the state branch's command"
grep -qF 'differs' build/selftest-differs.log || oops "changed command: no note that this checkout's command differs"
# With a remote, the pushed copy decides: moving the local state branch or the stored name changes nothing.
old=$(git rev-parse base); git remote add origin "$t"; git update-ref refs/remotes/origin/base "$old"
git branch -f base step
sh scripts/agent/real-run.sh >build/selftest-moved.log 2>&1 || oops "moved state branch: the pushed command did not run and pass"
[ -f build/evil ] || [ -f build/evil2 ] && oops "moved state branch: this checkout's command ran"
tail -1 "$rec" | grep -qF 'sh fake-real.sh' || oops "moved state branch: the record does not hold the pushed command"
git branch -f base "$old"
git config agent.stateBranch step
sh scripts/agent/real-run.sh >build/selftest-renamed.log 2>&1; got=$?
[ "$got" = 2 ] || oops "renamed state branch: exit $got, expected 2"
[ -f build/evil ] || [ -f build/evil2 ] && oops "renamed state branch: this checkout's command ran"
git config agent.stateBranch base; git remote remove origin
git reset -q --hard HEAD~1
n=$(wc -l <"$rec")
git config --unset agent.stateBranch
sh scripts/agent/real-run.sh >build/selftest-nostate.log 2>&1; got=$?
[ "$got" = 2 ] || oops "no state branch stored: exit $got, expected 2"
[ "$(wc -l <"$rec")" = "$n" ] || oops "no state branch stored: a record was written"
git config agent.stateBranch base
echo again >>step.txt && git add -A && git commit -q -m again
check pass 0 'since then: 1 commit(s)' 'nothing changed since'
REAL_FAKE=1 sh scripts/agent/real-run.sh >>build/selftest-real.log 2>&1 && oops "real run: a failing run exits 0"
check pass 0 'FAILED on a fake target' 'PASSED on a fake target'
grep -q 'RESULT: GREEN' build/agent-receipt.md || oops "real run: a failed real run changed the gate result"
echo dirty >scratch2.txt
sh scripts/agent/real-run.sh --status | grep -qF 'uncommitted changes are not in it' || oops "real run: --status does not warn about uncommitted changes"
sh scripts/agent/real-run.sh --record passed 'by hand' >build/selftest-dirty.log 2>&1 && oops "real run: recorded on a dirty worktree"
grep -qF 'commit first' build/selftest-dirty.log || oops "real run: the dirty-tree refusal does not say commit first"
rm -f scratch2.txt
sh scripts/agent/real-run.sh --status | grep -q '^FAILED' || oops "real run: the newest record (FAILED) does not win over the older PASSED"
git checkout -q -b fresh base
sh scripts/agent/real-run.sh --status | grep -qF 'NOT PROVEN here' || oops "real run: a record on another branch is not reported as NOT PROVEN here"
git checkout -q step
[ "$bad" = 0 ] && echo "gate self-check passed (work folder: $t)"
exit "$bad"
