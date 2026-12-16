# Sourced by gate.sh (after its cd to the worktree root): one test run at a time across all worktrees.
# Two runs at once take twice as long and fail timing tests.
# The lock is the folder <git common dir>/agent-gate-lock holding `pid` and `worktree`; mkdir is the atomic step.
# `kill -0 <pid>` tells whether the owner lives; in Git Bash it sees only MSYS pids, which is what $$ of an sh gives.
# GATE_LOCK_WAIT_SECS (default 1800) is the longest wait; GATE_LOCK_POLL_SECS (default 10) the pause between tries.
# A stale lock is moved aside with mv (one waiter wins) and a lock is released only while its pid file is ours.
# ponytail: a folder with no pid file (owner died between mkdir and the pid write) waits out the limit: rmdir it by hand.
lock_dir=$(cd "$(git rev-parse --git-common-dir)" && pwd)/agent-gate-lock
lock_held=

release_test_lock() {
  [ -n "$lock_held" ] || return 0
  lock_held=
  lock_pid=$(cat "$lock_dir/pid" 2>/dev/null)
  [ -z "$lock_pid" ] || [ "$lock_pid" = "$$" ] || return 0 # not ours any more: leave it alone
  rm -f "$lock_dir/pid" "$lock_dir/worktree"
  rmdir "$lock_dir"
}

# Returns 0 with the lock held (released at exit by the trap, or earlier by release_test_lock), 1 after the wait limit.
take_test_lock() {
  lock_limit=${GATE_LOCK_WAIT_SECS:-1800}; lock_poll=${GATE_LOCK_POLL_SECS:-10}
  case $lock_limit in ''|*[!0-9]*) lock_limit=1800 ;; esac
  case $lock_poll in ''|*[!0-9]*|0) lock_poll=10 ;; esac
  lock_waited=0; lock_said=0
  while ! mkdir "$lock_dir" 2>/dev/null; do
    lock_owner=$(cat "$lock_dir/pid" 2>/dev/null)
    lock_where=$(cat "$lock_dir/worktree" 2>/dev/null)
    if [ -n "$lock_owner" ] && ! kill -0 "$lock_owner" 2>/dev/null; then
      echo "test lock: left by pid $lock_owner ($lock_where), which is gone: taking it over"
      lock_old="$lock_dir.stale.$$"
      if [ "$(cat "$lock_dir/pid" 2>/dev/null)" = "$lock_owner" ] && mv "$lock_dir" "$lock_old" 2>/dev/null; then
        rm -f "$lock_old/pid" "$lock_old/worktree"; rmdir "$lock_old"
        continue
      fi
    fi
    if [ "$lock_waited" -ge "$lock_limit" ]; then
      echo "test lock: gave up after ${lock_waited}s waiting for the test lock held by ${lock_where:-another run} (pid ${lock_owner:-?}); lock folder: $lock_dir"
      return 1
    fi
    if [ "$lock_waited" = 0 ]; then echo "test lock: waiting for the test lock, held by ${lock_where:-another run} (pid ${lock_owner:-?}); only one test run at a time"
    elif [ $((lock_waited - lock_said)) -ge 60 ]; then lock_said=$lock_waited; echo "test lock: still waiting (${lock_waited}s), held by ${lock_where:-another run}"; fi
    sleep "$lock_poll"
    lock_waited=$((lock_waited + lock_poll))
  done
  lock_held=1
  trap release_test_lock EXIT
  trap 'exit 1' HUP INT TERM
  echo "$$" >"$lock_dir/pid"
  pwd >"$lock_dir/worktree"
}
