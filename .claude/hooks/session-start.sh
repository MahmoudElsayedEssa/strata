#!/bin/sh
# SessionStart: put the board in front of every session; warn on missing guards or a stale checkout.
dir=${CLAUDE_PROJECT_DIR:-.}
. "$dir/scripts/agent/config.sh" 2>/dev/null
[ -f "$dir/STATE.md" ] && { echo "=== STATE.md (agent board) ==="; cat "$dir/STATE.md"; }
hooks=$(git -C "$dir" rev-parse --git-common-dir 2>/dev/null)/hooks
case "$hooks" in /*|?:*) ;; *) hooks="$dir/$hooks" ;; esac
grep -q "pre-push guard" "$hooks/pre-push" 2>/dev/null || echo "WARNING: the git hooks (pre-push, pre-commit) are NOT installed in this clone, so nothing stops an agent push or commit on a protected branch: run sh scripts/agent/setup.sh"
if git -C "$dir" fetch -q origin "${STATE_BRANCH:-main}" 2>/dev/null \
  && ! git -C "$dir" merge-base --is-ancestor "origin/${STATE_BRANCH:-main}" HEAD 2>/dev/null; then
  echo "WARNING: this checkout ($(git -C "$dir" branch --show-current)) is behind origin/${STATE_BRANCH:-main}: agent rules and STATE.md here may be stale."
fi
left=$(cd "$dir" && sh scripts/agent/setup.sh --check 2>/dev/null)
[ $? = 1 ] && echo "WARNING: $(echo "$left" | grep -c .) template line(s) are still unfilled, and agents follow them as written: sh scripts/agent/setup.sh --check lists them."
echo "Reminder: the lead loop runs on the mid-tier model (Sonnet); planning goes to the planner agent."
exit 0
