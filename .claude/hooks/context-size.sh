#!/bin/sh
# Says when this session has grown big. Every call re-sends the whole context, so a long session pays for all
# of it again on each call (docs/autopilot.md#routing-who-does-what).
# UserPromptSubmit: past 200k tokens per call it says so. It never blocks a prompt.
# PreToolUse on Workflow|Agent: past 250k the main session may not start another build (a workflow or an
# implementer). It can still verify, review and write the board; /compact or a fresh session lifts it.
# Self-check: sh .claude/hooks/context-size.sh --check
# ponytail: fixed thresholds; make them per model if 1M-token sessions become normal work.
limit=200000
stop=250000

if [ "${1:-}" = "--check" ]; then
  t=$(mktemp)
  big='{"type":"assistant","message":{"usage":{"input_tokens":5,"cache_creation_input_tokens":2000,"cache_read_input_tokens":250000}}}'
  small='{"type":"assistant","message":{"usage":{"input_tokens":5,"cache_creation_input_tokens":2000,"cache_read_input_tokens":90000}}}'
  printf '%s\n' "$small" "$big" >"$t"
  loud=$(printf '{"transcript_path":"%s"}' "$t" | sh "$0")
  printf '%s\n' "$big" "$small" >"$t"
  quiet=$(printf '{"transcript_path":"%s"}' "$t" | sh "$0")
  printf '%s\n' "$big" '{"type":"system","subtype":"compact_boundary"}' >"$t"
  compacted=$(printf '{"transcript_path":"%s"}' "$t" | sh "$0")
  printf '%s\n' "$small" "$big" >"$t"
  pre() { printf '{"transcript_path":"%s","hook_event_name":"PreToolUse",%s}' "$t" "$1" | sh "$0" 2>/dev/null; echo "$?"; }
  workflow=$(pre '"tool_name":"Workflow"')
  builder=$(pre '"tool_name":"Agent","tool_input":{"subagent_type":"implementer"}')
  reviewer=$(pre '"tool_name":"Agent","tool_input":{"subagent_type":"reviewer"}')
  nested=$(pre '"agent_id":"a1","agent_type":"implementer","tool_name":"Workflow"')
  printf '%s\n' "$big" "$small" >"$t"
  light=$(pre '"tool_name":"Workflow"')
  rm -f "$t"
  case "$loud" in *252k*) ;; *) echo "context-size self-check FAILED: 252k context gave: $loud"; exit 1 ;; esac
  [ -z "$quiet" ] || { echo "context-size self-check FAILED: 92k context gave: $quiet"; exit 1; }
  [ -z "$compacted" ] || { echo "context-size self-check FAILED: just compacted gave: $compacted"; exit 1; }
  [ "$workflow$builder" = "22" ] || { echo "context-size self-check FAILED: a 252k session could start a build (Workflow: $workflow, implementer: $builder)"; exit 1; }
  [ "$reviewer$nested$light" = "000" ] || { echo "context-size self-check FAILED: refused what it must allow (reviewer: $reviewer, inside a subagent: $nested, 92k session: $light)"; exit 1; }
  echo "context-size self-check passed"
  exit 0
fi

# Windows paths arrive JSON-escaped (C:\\Users\\...); Git Bash reads them as C:/Users/...
input=$(cat)
path=$(printf '%s' "$input" | sed -n 's/.*"transcript_path"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | sed 's/\\\\/\//g')
[ -f "$path" ] || exit 0
# The main session's last model call; a subagent's usage inside a tool result must not count. Right after
# /compact that call still shows the old size, so stay quiet until the next one.
last=$(tail -c 2000000 "$path" | grep -e '"type":"assistant"' -e '"subtype":"compact_boundary"' | grep -v '"isSidechain":true' | tail -1)
case "$last" in *'"subtype":"compact_boundary"'*) exit 0 ;; esac
usage=$(printf '%s' "$last" | grep -o '"usage":{[^}]*' | head -1)
n=0
for key in input_tokens cache_creation_input_tokens cache_read_input_tokens; do
  v=$(printf '%s' "$usage" | sed -n "s/.*\"$key\":\([0-9]*\).*/\1/p")
  n=$((n + ${v:-0}))
done
k=$((n / 1000))
case "$input" in *'"hook_event_name":"PreToolUse"'*|*'"hook_event_name": "PreToolUse"'*)
  [ "$n" -ge "$stop" ] || exit 0
  # Only the main session's own calls: a hook that fires inside a subagent carries agent_id.
  case "$input" in *'"agent_id"'*) exit 0 ;; esac
  printf '%s' "$input" | grep -Eq '"tool_name"[[:space:]]*:[[:space:]]*"Workflow"|"subagent_type"[[:space:]]*:[[:space:]]*"implementer"' || exit 0
  echo "guard: this session sends about ${k}k tokens with every call. Past $((stop / 1000))k it may not start another build, because every call re-sends all of it. Finish what is running, write STATE.md and the task Handoff, and hand over to a fresh session (or /compact here); see docs/autopilot.md#routing-who-does-what." >&2
  exit 2 ;;
esac
[ "$n" -ge "$limit" ] || exit 0
printf '{"systemMessage":"This session now sends about %sk tokens with every call. A new topic is cheaper in a new session.","hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"Context check: this session re-sends about %sk tokens on every call. If this prompt starts a new topic, say so in one line and suggest a new session, after writing anything worth keeping into the task file or its Handoff. If it continues the current work, carry on, keep big reads in subagents, and hand over at the next natural break."}}\n' "$k" "$k"
