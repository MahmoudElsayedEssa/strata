#!/bin/sh
# One-time setup per clone, run in a checkout of the state branch: install the git guards and store the state branch's
# name in this clone's git config (real-run.sh takes the command agents may start from that branch). Safe to rerun.
# --check: list what the template still holds unfilled (agents follow an unfilled line as written); exit 1 when any.
cd "$(git rev-parse --show-toplevel)" || exit 2
if [ "${1:-}" = --check ]; then
  . scripts/agent/config.sh
  left=$(grep -n '<FILL: [A-Za-z0-9]' AGENTS.md docs/guides/*.md docs/decisions/*.md 2>/dev/null)
  [ "$PROJECT" = my-project ] && left=$(printf '%s\nscripts/agent/config.sh: PROJECT is still "my-project"' "$left")
  [ -z "$REAL_TARGET" ] && left=$(printf '%s\nscripts/agent/config.sh: REAL_TARGET is empty (what the product runs against for real)' "$left")
  case "$TEST_CMD" in "echo 'set TEST_CMD"*) left=$(printf '%s\nscripts/agent/config.sh: TEST_CMD is still the default (the full test suite)' "$left") ;; esac
  left=$(echo "$left" | grep .)
  [ -z "$left" ] && { echo "nothing left to fill in"; exit 0; }
  echo "$left"; exit 1
fi
hooks=$(git rev-parse --git-common-dir)/hooks
mkdir -p "$hooks"
for h in pre-push pre-commit; do cp "scripts/git-hooks/$h" "$hooks/$h"; chmod +x "$hooks/$h"; done
echo "git guards installed in $hooks"
. scripts/agent/config.sh
if [ "$(git branch --show-current)" = "$STATE_BRANCH" ]; then
  git config agent.stateBranch "$STATE_BRANCH" && echo "state branch for this clone: $STATE_BRANCH (real-run.sh runs the REAL_RUN_CMD written there)"
else
  echo "WARNING: this checkout is not on $STATE_BRANCH, so the state branch was not stored: run setup.sh in a checkout of it (real-run.sh needs it)"
fi
command -v python >/dev/null || command -v python3 >/dev/null || echo "WARNING: python not found (usage.py and junit-summary.py need it)"
