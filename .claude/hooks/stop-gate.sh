#!/bin/sh
# Stop hook: blocks stopping only when uncommitted work edits an applied migration (exit 2).
# Quality is guidance (docs/guides/), not a hook.
input=$(cat)
printf '%s' "$input" | grep -q '"stop_hook_active"[[:space:]]*:[[:space:]]*true' && exit 0
cd "${CLAUDE_PROJECT_DIR:-.}" 2>/dev/null || exit 0
. scripts/agent/config.sh 2>/dev/null
[ -n "${MIGRATION_DIRS:-}" ] || exit 0
# shellcheck disable=SC2086
edited=$(git status --porcelain -- $MIGRATION_DIRS 2>/dev/null | grep -v '^??' | grep -v '^A ')
[ -z "$edited" ] && exit 0
echo "stop gate: applied migrations were edited (migrations are additive; add a new one instead):
$edited" >&2
exit 2
