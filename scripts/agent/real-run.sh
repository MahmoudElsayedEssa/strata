#!/bin/sh
# The real run: the product against its real target (REAL_TARGET and REAL_RUN_CMD in config.sh). Green tests prove the
# Contract; only this proves the product. Every run is kept, one line each, for every worktree of this clone; gate.sh
# prints the newest one in this branch's history on every receipt, with what changed since.
# Usage: sh scripts/agent/real-run.sh                              run REAL_RUN_CMD and record the result
#        sh scripts/agent/real-run.sh --record passed|failed "<what was run, by whom, what it showed>"   a run a person made
#        sh scripts/agent/real-run.sh --status                     one line: the newest record in HEAD's history
# The command that runs is always the one on the state branch (the branch setup.sh stored in this clone's git config),
# never this checkout's: a branch cannot change what agents may start. It runs before this checkout's config.sh is read.
# In a clone with a remote it is the pushed copy, origin/<state branch>: agents cannot push, so moving the local branch
# or the stored name changes nothing.
# A record names a commit, so the worktree must be clean. Output of the run: build/real-run.log.
# Run it in the background and wait for it to end: a call cut off at its timeout records nothing.
cd "$(git rev-parse --show-toplevel)" || exit 2
record="$(git rev-parse --git-common-dir)/agent-real-runs"
tab=$(printf '\t')
clean() { [ -z "$(git status --porcelain)" ] || { echo "commit first: a real run is recorded for a commit, and uncommitted work is not in one" >&2; exit 2; }; }
save() { printf '%s\t%s\t%s\t%s\n' "$(git rev-parse HEAD)" "$(date '+%Y-%m-%d %H:%M')" "$1" "$(printf '%s' "$2" | tr '\t\n\r' '   ')" >>"$record"; }
# value <file> <name>: what a config file gives a variable, read in a process that inherits nothing from this one.
value() { env -i PATH="$PATH" sh -c '. "$1" >/dev/null 2>&1; eval "printf %s \"\$$2\""' value "$1" "$2"; }

case "${1:-}" in
  --status|--record) ;;
  '')
    clean
    state=$(git config agent.stateBranch) || { echo "this clone does not know its state branch: run sh scripts/agent/setup.sh in a checkout of it first" >&2; exit 2; }
    if git remote get-url origin >/dev/null 2>&1; then
      git rev-parse -q --verify "refs/remotes/origin/$state" >/dev/null || { echo "origin/$state does not exist: the real run agents may start is the one pushed on the state branch. Ask the product owner." >&2; exit 2; }
      state="origin/$state"
    fi
    mkdir -p build
    git show "$state:scripts/agent/config.sh" >build/.state-config 2>/dev/null || { echo "scripts/agent/config.sh cannot be read on $state: ask the product owner" >&2; exit 2; }
    cmd=$(value ./build/.state-config REAL_RUN_CMD)
    [ -n "$cmd" ] || { echo "REAL_RUN_CMD is empty on $state: no real run may be started from here. Ask the product owner to run the product on its real target, then record it with --record." >&2; exit 2; }
    [ "$cmd" = "$(value ./scripts/agent/config.sh REAL_RUN_CMD)" ] || echo "note: this checkout's REAL_RUN_CMD differs from the one on $state; the one on $state runs" >&2
    if sh -c "$cmd" >build/real-run.log 2>&1; then rc=0; else rc=$?; fi
    last=$(grep . build/real-run.log | tail -1)
    if [ "$rc" = 0 ]; then save PASSED "$cmd | last line: $last"; else save FAILED "$cmd (exit $rc, build/real-run.log) | last line: $last"; fi ;;
  *) echo 'usage: real-run.sh [--status | --record passed|failed "<what was run, by whom, what it showed>"]' >&2; exit 2 ;;
esac

. scripts/agent/config.sh

if [ "${1:-}" = --record ]; then
  [ -n "$REAL_TARGET" ] || { echo "set REAL_TARGET in scripts/agent/config.sh first: what the product runs against for real" >&2; exit 2; }
  clean
  case "${2:-}" in passed) result=PASSED ;; failed) result=FAILED ;; *) echo 'usage: real-run.sh --record passed|failed "<what was run, by whom, what it showed>"' >&2; exit 2 ;; esac
  [ -n "${3:-}" ] || { echo "say what was run, by whom and what it showed" >&2; exit 2; }
  save "$result" "$3"
fi

if [ -z "$REAL_TARGET" ]; then
  echo "not set up: REAL_TARGET is empty in scripts/agent/config.sh, so nothing here can be called proven"
elif [ ! -s "$record" ]; then
  echo "NOT PROVEN: no real run on $REAL_TARGET is recorded in this clone"
else
  sha=; newest=
  while IFS="$tab" read -r s w r t || [ -n "$s" ]; do
    git rev-parse -q --verify "$s^{commit}" >/dev/null 2>&1 || continue
    newest="$r on $w, was at $(printf '%s' "$s" | cut -c1-7)"
    if git merge-base --is-ancestor "$s" HEAD 2>/dev/null; then sha=$s; when=$w; result=$r; what=$t; fi
  done <"$record"
  if [ -z "$sha" ]; then
    printf '%s\n' "NOT PROVEN here: no real run is in this branch's history${newest:+ (the newest, $newest)}"
  else
    n=$(git rev-list --first-parent --count "$sha"..HEAD)
    if [ "$n" = 0 ]; then since="nothing changed since"
    else since="since then: $n commit(s),$(git diff --shortstat "$sha" HEAD)"; fi
    [ -z "$(git status --porcelain)" ] || since="$since; uncommitted changes are not in it"
    printf '%s\n' "$result on $REAL_TARGET at $(printf '%s' "$sha" | cut -c1-7) ($when): $what; $since"
  fi
fi
[ "${1:-}" = --status ] || [ "$(tail -1 "$record" | cut -f3)" = PASSED ]
