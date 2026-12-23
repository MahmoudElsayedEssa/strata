#!/bin/sh
# The proof gate. Usage: sh scripts/agent/gate.sh <base-branch> [--dry-run|--reuse]
# --reuse: exit 0 at once when the last receipt is GREEN for this same committed tree and base commit.
# Fails only on what can break production: build, tests (minus docs/known-failures.md), secrets,
# edits to applied migrations. Style findings are notes for the reviewer. Writes build/agent-receipt.md.
# GREEN means the tests pass. It never means the product works: the receipt's "Real run" section says when the product
# last ran on its real target and what changed since (scripts/agent/real-run.sh). It does not change the RESULT.
# Tests: with TEST_RESULTS and TEST_SOME_CMD set, 1 to 3 failed classes are rerun alone once; a pass there is FLAKY, not RED.
# A test command that fails while no test in the XML failed did not finish: RED. A GREEN run on a clean tree is remembered
# by tree hash for all worktrees (the same tree is not tested twice). One test run at a time: scripts/agent/test-lock.sh.
# SPEED_CMD (speed targets) runs with the tests and is remembered with them; SCAN_CMD (security) runs on every gate run
# but --reuse. A failure is RED; when one is not set the receipt says NOT RUN, so it is not taken for a pass.
# Self-check of all of it with a fake test command: sh scripts/agent/gate-selftest.sh
base=${1:?usage: gate.sh <base-branch> [--dry-run|--reuse]}; opt=${2:-}
cd "$(git rev-parse --show-toplevel)" || exit 2
. scripts/agent/config.sh
mkdir -p build
receipt=build/agent-receipt.md; log=build/agent-gate.log
dirty=$(git status --porcelain | grep -c . || true)
tree=$(sh scripts/agent/tree-hash.sh)
base_sha=$(git rev-parse "$base" 2>/dev/null)
# A clean worktree makes $tree the committed tree.
if [ "$opt" = "--reuse" ] && [ "$dirty" = 0 ] && [ -f "$receipt" ] && tail -1 "$receipt" | grep -q 'RESULT: GREEN' \
  && grep -qF -- "- tree: \`$tree\`" "$receipt" && grep -qF -- "base: \`$base\` at \`$base_sha\`" "$receipt"; then
  echo "gate: reused $receipt (tree $tree, base $base at $base_sha)"
  echo "real run now: $(sh scripts/agent/real-run.sh --status)"
  exit 0
fi
: >"$log"
mb=$(git merge-base "$base" HEAD) || { echo "unknown base $base" >&2; exit 2; }
changed=$( { git diff --name-only "$mb"; git ls-files --others --exclude-standard; } | sort -u)
fail=0
{
  echo "# Gate receipt"; echo
  echo "- commit: \`$(git rev-parse --short HEAD)\` (uncommitted files: $dirty), base: \`$base\` at \`$base_sha\`, $(date '+%Y-%m-%d %H:%M')"
  echo "- tree: \`$tree\` (\`sh scripts/agent/tree-hash.sh\` prints the current one)"
  echo; echo "## Changed files ($(echo "$changed" | grep -c .))"; echo "$changed" | sed 's/^/- /'
  echo; echo "## Checks"
} >"$receipt"
check() { if [ -z "$2" ]; then echo "- $1: ok" >>"$receipt"; else fail=1; printf -- '- %s: FAILED\n```\n%s\n```\n' "$1" "$(echo "$2" | head -10)" >>"$receipt"; fi; }
# Added lines: tracked changes and untracked files (builders run the gate before they commit).
added() { git diff "$mb" -U0 -- "$@" | grep -a '^+[^+]'; git ls-files --others --exclude-standard -- "$@" | while IFS= read -r f; do sed 's/^/+/' "$f"; done; }

check "no secret-looking strings" "$(added . | grep -aE -- "$SECRET_PATTERN" | sed -E 's/(.{12}).*/\1... (redacted)/')"
if [ -n "$MIGRATION_DIRS" ]; then
  # shellcheck disable=SC2086
  check "applied migrations unchanged" "$(git diff --name-status "$mb" -- $MIGRATION_DIRS | grep -v '^A')"
fi

notes=""
note() { [ -n "$2" ] && notes=$(printf '%s\n- %s:\n```\n%s\n```' "$notes" "$1" "$(echo "$2" | head -10)"); return 0; }
note "whitespace (git diff --check)" "$(git diff --check "$mb" 2>&1)"
note "added comment lines (docs/guides/code.md: let the code say it)" "$(added . | grep -aE '^\+[[:space:]]*(//|#[^!]|/\*|\*[[:space:]/])' | grep -aviE 'shellcheck|noqa|eslint|ktlint|copyright|SPDX')"
note "new repo-root files (scratch belongs in build/)" "$(echo "$changed" | grep -v / | grep -vxFf scripts/agent/root-files.txt 2>/dev/null)"

if [ "$opt" = --dry-run ]; then
  { echo; echo "## Would run"; [ -n "$BUILD_CMD" ] && echo "- $BUILD_CMD"; echo "- $TEST_CMD"; [ -n "$SCAN_CMD" ] && echo "- $SCAN_CMD"; [ -n "$SPEED_CMD" ] && echo "- $SPEED_CMD"; } >>"$receipt"
else
  proof="$(git rev-parse --git-common-dir)/agent-gate-proofs/$tree"
  stamp=build/.gate-start
  py=$(command -v python || command -v python3)
  junit() { "$py" -I scripts/agent/junit-summary.py "$TEST_RESULTS" "$1" docs/known-failures.md ${2:+"$2"}; }
  if [ -n "$tree" ] && [ -f "$proof" ]; then
    echo "- tests: not run again, already GREEN for this exact tree:" >>"$receipt"; cat "$proof" >>"$receipt"
  elif . scripts/agent/test-lock.sh && ! take_test_lock; then
    fail=1; echo "- tests: NOT RUN, the test lock stayed with another gate" >>"$receipt"
  else
    if [ -n "$BUILD_CMD" ]; then
      if sh -c "$BUILD_CMD" >>"$log" 2>&1; then echo "- build: ok" >>"$receipt"; else fail=1; echo "- build: FAILED ($log)" >>"$receipt"; fi
    fi
    touch "$stamp"
    sh -c "$TEST_CMD" >>"$log" 2>&1; rc=$?
    if [ -n "$TEST_RESULTS" ] && [ -z "$py" ]; then
      fail=1; echo "- tests: NOT READ, python is not installed (junit-summary.py needs python or python3), so the results cannot be checked: install it" >>"$receipt"
    elif [ -n "$TEST_RESULTS" ]; then
      summary=$(junit "$stamp"); ok=$?
      # A class that fails in the full run and passes alone is flaky, not broken by this change; more than 3 is breakage.
      again=$(echo "$summary" | sed -n 's/^  - NEW FAILURE: \([^ ]*\) | .*/\1/p' | sort -u)
      n=$(echo "$again" | grep -c .)
      if [ "$ok" != 0 ] && [ -n "$TEST_SOME_CMD" ] && [ "$n" -ge 1 ] && [ "$n" -le 3 ]; then
        echo "$summary" >build/.gate-first; touch build/.gate-retry
        for c in $again; do sh -c "$TEST_SOME_CMD $c" >>"$log" 2>&1; done
        summary=$(junit build/.gate-retry build/.gate-first); ok=$?
      fi
      echo "$summary" >>"$receipt"
      [ "$ok" = 0 ] || fail=1
      if [ "$rc" != 0 ] && echo "$summary" | grep -q '^- tests: .* 0 failed'; then
        fail=1; echo "- tests: the test command failed but no test failed: it did not finish (exit $rc, $log)" >>"$receipt"
      fi
    elif [ $rc -ne 0 ]; then fail=1; summary="- tests: FAILED, exit $rc ($log)"; echo "$summary" >>"$receipt"
    else summary="- tests: ok"; echo "$summary" >>"$receipt"; fi
    if [ -z "${SPEED_CMD:-}" ]; then line="- speed check: NOT RUN, SPEED_CMD is empty in scripts/agent/config.sh"
    elif sh -c "$SPEED_CMD" >build/agent-speed.log 2>&1; then line="- speed check: ok"
    else fail=1; line=$(printf -- '- speed check: FAILED (build/agent-speed.log)\n```\n%s\n```' "$(tail -10 build/agent-speed.log)"); fi
    printf '%s\n' "$line" >>"$receipt"; summary=$(printf '%s\n%s' "$summary" "$line")
    # Remember a clean GREEN run; FLAKY is a doubt, not a proof.
    if [ $fail -eq 0 ] && [ "$dirty" = 0 ] && [ -n "$tree" ] && ! echo "$summary" | grep -q FLAKY; then
      mkdir -p "${proof%/*}" && printf '%s\n  - proved by a test run on %s, commit %s\n' "$summary" "$(date '+%Y-%m-%d %H:%M')" "$(git rev-parse --short HEAD)" >"$proof"
    fi
    release_test_lock
  fi
  # After the lock is free, and also for a tree already proved: an advisory list changes while the tree does not.
  # Its output can quote a secret it found, so the receipt names the log and never copies it.
  if [ -z "${SCAN_CMD:-}" ]; then echo "- security scan: NOT RUN, SCAN_CMD is empty in scripts/agent/config.sh" >>"$receipt"
  elif sh -c "$SCAN_CMD" >build/agent-scan.log 2>&1; then echo "- security scan: ok" >>"$receipt"
  else rc=$?; fail=1; echo "- security scan: FAILED, exit $rc (read build/agent-scan.log; it can hold a secret, so do not quote it)" >>"$receipt"; fi
fi

printf '\n## Real run (green tests are not proof that the product works)\n- %s\n' "$(sh scripts/agent/real-run.sh --status)" >>"$receipt"
[ -n "$notes" ] && printf '\n## Notes for the reviewer (not failures)\n%s\n' "$notes" >>"$receipt"
{ echo; if [ $fail -ne 0 ]; then echo "**RESULT: RED**"; elif [ "$opt" = --dry-run ]; then echo "**RESULT: DRY RUN, nothing was tested**"; else echo "**RESULT: GREEN**"; fi; } >>"$receipt"
cat "$receipt"; exit $fail
