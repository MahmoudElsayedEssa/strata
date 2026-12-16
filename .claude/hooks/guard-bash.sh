#!/bin/sh
# PreToolUse guard for Bash/PowerShell: refuses what is irreversible or hurts other sessions (docs/autopilot.md,
# 'Never without an explicit yes'). Exit 2 blocks the call and shows the message to Claude. Works on the raw JSON (no jq).
# This guard is a speed bump that catches mistakes, not a lock: an agent can write the AGENT_ALLOW_* prefix itself.
# The real stop is the pre-push git hook (scripts/git-hooks, installed by scripts/agent/setup.sh) plus the rule that a
# prefix is used only after the product owner's yes in chat. Every rule reads the command only, not its description.
# Self-check: sh .claude/hooks/guard-bash.sh --check
if [ "${1:-}" = "--check" ]; then
  bad=0
  d1=$(mktemp -d); d2=$(mktemp -d); mkdir -p "$d1/scripts/agent" "$d2/scripts/agent"
  printf 'PROTECTED_BRANCHES="main"\nTEST_CMD="pytest"\nTEST_SOME_CMD="pytest -k"\n' >"$d1/scripts/agent/config.sh"
  printf 'PROTECTED_BRANCHES="main"\nTEST_CMD="pytest"\nTEST_SOME_CMD=""\n' >"$d2/scripts/agent/config.sh"
  expect() { # expect <exit code> <agent type, '' for the main session> <command> [<description>]
    printf '{"agent_type":"%s","tool_input":{"command":"%s","description":"%s"}}' "$2" "$3" "${4:-}" | CLAUDE_PROJECT_DIR=${DIR:-$d1} sh "$0" >/dev/null 2>&1
    got=$?
    [ "$got" = "$1" ] || { echo "guard self-check FAILED: agent '$2', command '$3': exit $got, expected $1"; bad=1; }
  }
  expect 0 '' 'ls'
  expect 2 '' 'git push --force origin x'
  expect 2 '' 'git push origin main'
  expect 2 '' 'AGENT_ALLOW_PUSH=1 git push origin HEAD:main'
  expect 2 '' 'AGENT_ALLOW_PUSH=1 git push origin HEAD:refs/heads/main'
  expect 2 '' 'git push origin feature'
  expect 0 '' 'AGENT_ALLOW_PUSH=1 git push origin feature'
  expect 2 '' 'sh scripts/agent/push.sh main'
  expect 2 '' 'cd x && ./scripts/agent/push.sh main'
  expect 2 '' 'AGENT_ALLOW_X=1 bash scripts/agent/push.sh main'
  expect 0 '' 'AGENT_ALLOW_PUSH=1 sh scripts/agent/push.sh main'
  expect 0 '' 'cat scripts/agent/push.sh'
  expect 0 '' 'grep -n receipt scripts/agent/push.sh'
  expect 0 '' 'sh -n scripts/agent/push.sh'
  expect 2 '' 'gh pr create --fill'
  expect 2 '' 'ssh root@host ls'
  expect 2 '' './gradlew --stop'
  expect 2 '' 'cmd /c rd /s /q build'
  expect 2 '' 'cmd //c rd //s //q build'
  expect 2 '' 'Remove-Item -Recurse -Force build'
  expect 2 '' 'rm -rf build/tmp'
  expect 2 '' '/bin/rm -fr build'
  expect 2 '' 'find build -delete'
  expect 2 '' 'python -c import shutil; shutil.rmtree(1)'
  expect 0 '' 'AGENT_ALLOW_DELETE=1 rm -rf build/tmp'
  expect 0 '' 'git rm -r --cached docs/old'
  expect 0 '' 'rm -f build/a.log && grep -r foo docs'
  expect 0 '' 'docker rm -f db'
  expect 0 '' 'git worktree remove ../x' 'Remove the worktree instead of rm -rf'
  expect 0 '' 'sh scripts/agent/gate.sh main'
  expect 0 verifier 'sh scripts/agent/gate.sh main --reuse'
  expect 2 implementer 'cd ../wt && sh scripts/agent/gate.sh main'
  expect 2 implementer './scripts/agent/gate.sh main'
  expect 2 scout 'bash scripts/agent/gate.sh main --dry-run'
  expect 0 implementer 'grep -n reuse scripts/agent/gate.sh'
  expect 0 reviewer 'sh -n scripts/agent/gate.sh'
  expect 0 reviewer 'git diff a...b -- scripts/agent/gate.sh'
  expect 2 implementer 'pytest'
  expect 2 implementer 'pytest -k'
  expect 0 implementer 'CI=1 pytest -k test_one'
  expect 2 implementer 'pytest -k test_one && pytest'
  expect 2 reviewer 'pytest -k test_one'
  expect 2 planner 'cd x && pytest'
  expect 0 scout 'grep -rn pytest docs'
  expect 0 reviewer 'ls' 'Check whether pytest passes'
  # Regression: bash 3.2 (macOS sh) fails to parse an unparenthesised case pattern inside $( ), and the fallback then
  # denied every command of a reviewer, scout or planner. A harmless command must pass for each of these roles.
  for r in reviewer scout planner implementer; do
    expect 0 "$r" 'echo hi'
    expect 0 "$r" 'git rev-parse HEAD'
    expect 0 "$r" 'git diff main...HEAD -- strata'
  done
  # The guard itself must not print a shell error on a harmless command (a parse error can still exit 0 elsewhere).
  err=$(printf '{"agent_type":"reviewer","tool_input":{"command":"echo hi"}}' | CLAUDE_PROJECT_DIR=$d1 sh "$0" 2>&1 >/dev/null)
  [ -z "$err" ] || { echo "guard self-check FAILED: harmless command as reviewer printed: $err"; bad=1; }
  DIR=$d2 expect 0 implementer 'pytest'
  DIR=$d2 expect 2 reviewer 'pytest'
  [ "$bad" = 0 ] && echo "guard self-check passed"
  exit "$bad"
fi
input=$(cat)
. "${CLAUDE_PROJECT_DIR:-.}/scripts/agent/config.sh" 2>/dev/null
# The command alone; JSON escapes undone (\n = a new command, \" and \\ = the character).
only=$(printf '%s' "$input" | tr '\n' ' ' | grep -o '"command"[[:space:]]*:[[:space:]]*"\(\\.\|[^"\\]\)*"' | head -1 \
  | sed -E 's/^"command"[[:space:]]*:[[:space:]]*"//; s/"$//; s/\\\\/\x01/g; s/\\n/;/g; s/\\"/"/g; s/\x01/\\/g')
[ -n "$only" ] || only=$(printf '%s' "$input" | tr '\n' ' ')
deny() { echo "guard: $1 (docs/autopilot.md, 'Never without an explicit yes')." >&2; exit 2; }
has() { printf '%s' "$only" | grep -Eiq "$1"; }
# The commands of $only one by one, without a leading VAR=value prefix.
segs() { printf '%s\n' "$only" | sed -E 's/&&|[;|]/\n/g' | sed -E 's/^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+)*//'; }
# runs <script name>: a command that runs the script (sh/bash/./ or the path alone), not one that merely names it.
runs() { has '(^|[;&|(])[[:space:]]*([A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+)*((sh|bash)([[:space:]]+-[a-mo-z]+)*[[:space:]]+)?[^[:space:];&|"]*'"$1"; }

if has 'git( -C [^ ]+)? push'; then
  has 'git( -C [^ ]+)? push[^|]*(--force|-f )' && deny "force push is never allowed for agents"
  for p in $PROTECTED_BRANCHES; do
    has "git( -C [^ ]+)? push[^;&|]*([[:space:]:/+]|refs/heads/)$p([[:space:];&|\"]|\$)" && deny "'$p' is pushed only through scripts/agent/push.sh after the product owner's yes"
  done
  has 'AGENT_ALLOW_PUSH=1' || deny "push needs the product owner's yes; then prefix the one command with AGENT_ALLOW_PUSH=1"
fi
if runs 'push\.sh' && ! has 'AGENT_ALLOW_PUSH=1'; then deny "ask the product owner first, then AGENT_ALLOW_PUSH=1"; fi
has '(^|[^a-z])(ssh|scp|sftp|rsync) [^|]*@' && deny "no remote shells or copies to servers"
if has 'gh (pr (merge|create)|workflow run|release create)' && ! has 'AGENT_ALLOW_PUSH=1'; then
  deny "PRs, workflow runs and releases need the product owner's yes; then prefix AGENT_ALLOW_PUSH=1"
fi
has 'gradlew(\.bat)?[^;&|]* --stop' && deny "'gradlew --stop' stops every Gradle daemon on the machine and kills other sessions' builds. Use --no-daemon"

# A recursive delete can follow a link out of its folder: one took 13 sibling worktrees with it.
# ponytail: text matching; a search for these words or a commit message that quotes them is refused too.
q="'"; sep="(^|[;&|(\"$q[:space:]])"
plain=$(printf '%s' "$only" | sed -E 's/git( -C "?[^" ]+"?)? rm / /g')
gone() { printf '%s' "$plain" | grep -Eiq "$1"; }
if { gone "$sep"'(rd|rmdir|del|erase)[[:space:]]+(/{1,2}[a-z][[:space:]]+)*/{1,2}s([^a-z]|$)' \
  || gone "$sep"'(Remove-Item|ri|rm|rd|rmdir|del|erase)([[:space:]][^;&|]*)?[[:space:]]-r(e|ec|ecu|ecur|ecurs|ecurse)?([^a-z]|$)' \
  || gone "(^|[;&|(\"$q[:space:]/])"'rm([[:space:]][^;&|]*)?[[:space:]](-[fivd]*r[rfivd]*|--recursive)([^a-z-]|$)' \
  || gone "$sep"'find[[:space:]][^;&|]*[[:space:]]-delete([^a-z]|$)' \
  || gone 'rmtree|\]::Delete\('; } && ! has 'AGENT_ALLOW_DELETE=1'; then
  deny "a recursive delete needs the product owner's yes: remove a worktree with git worktree remove, clean build output with the build tool; after a yes and a check for links, prefix the one command with AGENT_ALLOW_DELETE=1"
fi

# Who runs the tests: the verifier or the lead runs gate.sh. A hook that fires inside a subagent carries "agent_type";
# the main session carries none, so nothing here limits the lead. Without the field these rules do not fire.
agent=$(printf '%s' "$input" | grep -o '"agent_type"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed -E 's/.*"([^"]*)"$/\1/')
none='@@none@@'; tc=${TEST_CMD:-$none}; ts=${TEST_SOME_CMD:-$none}
case "$agent" in
  implementer|reviewer|scout|planner)
    runs 'gate\.sh' && deny "a $agent does not run gate.sh: the verifier or the lead runs it once per round (read build/agent-receipt.md)" ;;
esac
case "$agent" in
  implementer)
    # TEST_SOME_CMD with names is the builder's; the whole suite only when there is no TEST_SOME_CMD.
    if [ -n "${TEST_SOME_CMD:-}" ] && [ -n "$(segs | while IFS= read -r s; do case "$s" in ("$ts "?*) ;; ("$tc"*|"$ts"*) echo x ;; esac; done)" ]; then
      deny "a builder runs only its own tests: $TEST_SOME_CMD <names>; the gate runs the suite"
    fi ;;
  reviewer|scout|planner)
    [ -z "$(segs | while IFS= read -r s; do case "$s" in ("$tc"*|"$ts"*) echo x ;; esac; done)" ] \
      || deny "a $agent runs no tests: read build/agent-receipt.md" ;;
esac
exit 0
