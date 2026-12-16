#!/bin/sh
# Push a protected branch: only with the product owner's yes, only with a green gate receipt for this exact tree.
# Usage: AGENT_ALLOW_PUSH=1 sh scripts/agent/push.sh <branch>
set -eu
branch=${1:?usage: AGENT_ALLOW_PUSH=1 sh scripts/agent/push.sh <branch>}
cd "$(git rev-parse --show-toplevel)"
[ "${AGENT_ALLOW_PUSH:-0}" = 1 ] || { echo "needs the product owner's yes in chat, then AGENT_ALLOW_PUSH=1" >&2; exit 1; }
[ "$(git symbolic-ref --short -q HEAD)" = "$branch" ] || { echo "run this where $branch is checked out" >&2; exit 2; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "commit or drop local changes first" >&2; exit 1; }
if git fetch -q origin "$branch" 2>/dev/null; then
  git merge-base --is-ancestor "origin/$branch" HEAD || { echo "origin/$branch has commits you lack; merge them first" >&2; exit 1; }
fi
tree=$(sh scripts/agent/tree-hash.sh)
grep -q "tree: \`$tree\`" build/agent-receipt.md 2>/dev/null && grep -q 'RESULT: GREEN' build/agent-receipt.md \
  || { echo "no GREEN receipt for this tree: run sh scripts/agent/gate.sh <base> first" >&2; exit 1; }
git push origin "$branch"
