#!/bin/sh
# Task board from tasks/: status, days since last commit, title.
# Flags statuses outside the enum in tasks/README.md.
cd "$(git rev-parse --show-toplevel)" || exit 2
now=$(date +%s)
printf '%-16s %5s  %s\n' STATUS DAYS TASK
for f in tasks/T-*.md; do
  s=$(grep -m1 -iE '^(- )?\**status\**:' "$f" | sed -E 's/.*[Ss]tatus\**:\**[[:space:]]*//; s/[[:space:]`*].*//' | tr 'A-Z' 'a-z')
  case "$s" in todo|contract|building|review|done|waiting-human|blocked) ;; *) s="?${s:-none}" ;; esac
  t=$(git log -1 --format=%ct -- "$f" 2>/dev/null); t=${t:-$now}
  printf '%-16s %5s  %s\n' "$s" $(( (now - t) / 86400 )) "$(basename "$f" .md)"
done | sort
