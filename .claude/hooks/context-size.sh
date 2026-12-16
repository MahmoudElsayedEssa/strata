#!/bin/sh
# Says when this session has grown big. Every call re-sends the whole context, so a long session pays for all
# of it again on each call (docs/autopilot.md#routing-who-does-what).
# UserPromptSubmit: past 200k tokens per call it says so. It never blocks anything.
# There is no build limit: the product owner removed it (2026-12-16) so the autopilot lead never stops for size;
# when the context fills, Claude Code compacts it and the lead carries on from STATE.md and the task file.
# Self-check: sh .claude/hooks/context-size.sh --check
limit=200000

if [ "${1:-}" = "--check" ]; then
  t=$(mktemp)
  big='{"type":"assistant","message":{"usage":{"input_tokens":5,"cache_creation_input_tokens":2000,"cache_read_input_tokens":250000}}}'
  small='{"type":"assistant","message":{"usage":{"input_tokens":5,"cache_creation_input_tokens":2000,"cache_read_input_tokens":90000}}}'
  printf '%s\n' "$small" "$big" >"$t"
  loud=$(printf '{"transcript_path":"%s"}' "$t" | sh "$0")
  pre=$(printf '{"transcript_path":"%s","hook_event_name":"PreToolUse","tool_name":"Workflow"}' "$t" | sh "$0" 2>&1; echo "rc=$?")
  printf '%s\n' "$big" "$small" >"$t"
  quiet=$(printf '{"transcript_path":"%s"}' "$t" | sh "$0")
  printf '%s\n' "$big" '{"type":"system","subtype":"compact_boundary"}' >"$t"
  compacted=$(printf '{"transcript_path":"%s"}' "$t" | sh "$0")
  rm -f "$t"
  case "$loud" in *252k*) ;; *) echo "context-size self-check FAILED: 252k context gave: $loud"; exit 1 ;; esac
  [ -z "$quiet" ] || { echo "context-size self-check FAILED: 92k context gave: $quiet"; exit 1; }
  [ -z "$compacted" ] || { echo "context-size self-check FAILED: just compacted gave: $compacted"; exit 1; }
  [ "$pre" = "rc=0" ] || { echo "context-size self-check FAILED: a 252k session was refused a build: $pre"; exit 1; }
  echo "context-size self-check passed"
  exit 0
fi

# Windows paths arrive JSON-escaped (C:\\Users\\...); Git Bash reads them as C:/Users/...
input=$(cat)
# Older settings may still call this before Workflow|Agent: it never refuses a tool.
case "$input" in *'"hook_event_name":"PreToolUse"'*|*'"hook_event_name": "PreToolUse"'*) exit 0 ;; esac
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
[ "$n" -ge "$limit" ] || exit 0
printf '{"systemMessage":"This session now sends about %sk tokens with every call. A new topic is cheaper in a new session.","hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"Context check: this session re-sends about %sk tokens on every call. If this prompt starts a new topic, say so in one line and suggest a new session. If it continues the current work (the autopilot included), carry on and do not stop or hand over for size: keep big reads in subagents and keep STATE.md and the task Log current so work survives a compaction."}}\n' "$k" "$k"
