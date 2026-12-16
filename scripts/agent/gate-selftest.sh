#!/bin/sh
# Self-check of gate.sh with a fake test command that writes JUnit XML (scenario in $FAKE):
#   green; real failure RED; fails in the run and passes alone -> FLAKY, GREEN, not remembered
#   more than 3 failed classes -> RED, nothing rerun; unfinished run (exit 1, no failed test) -> RED
#   a secret in a new untracked file -> RED, and the receipt does not print it
#   a GREEN run on a clean tree is remembered: not run again on the same tree, run again on a new one
#   test lock: waits for a live holder then runs; takes over a dead pid; RED at the wait limit; gone after GREEN and RED
# Usage: sh scripts/agent/gate-selftest.sh
# It works in a new folder under the system temp folder and leaves it there (a few KB): no recursive deletes.
set -u
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d) && cd "$t" || exit 2
git init -q -b base . && git config user.email selftest@example.invalid && git config user.name selftest && git config core.autocrlf false
mkdir -p scripts/agent docs
cp "$here/gate.sh" "$here/junit-summary.py" "$here/tree-hash.sh" "$here/test-lock.sh" "$here/config.sh" scripts/agent/
: >scripts/agent/root-files.txt
echo '# Known failures' >docs/known-failures.md
echo 'build/' >.gitignore
cat >>scripts/agent/config.sh <<'EOF2'
TEST_CMD="sh fake-test.sh"; TEST_SOME_CMD="sh fake-test.sh --only"; TEST_RESULTS="build/results"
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
check pass 0 'tests: 2 run, 2 passed' 'NOT RUN'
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

# Clean tree again: a GREEN run is remembered; the same tree is not tested again, a new tree is.
rm -f scratch.txt
check pass 0 'tests: 2 run, 2 passed' 'not run again'
[ -n "$(ls "$proofs" 2>/dev/null)" ] || oops "pass: no proof remembered"
check real 0 'not run again, already GREEN for this exact tree' 'NEW FAILURE'
[ -f build/.fake-run ] && oops "the tests ran again for a tree already proved"
echo more >>step.txt && git add -A && git commit -q -m more
check real 1 'NEW FAILURE: FooTest | works' 'not run again'
[ "$bad" = 0 ] && echo "gate self-check passed (work folder: $t)"
exit "$bad"
