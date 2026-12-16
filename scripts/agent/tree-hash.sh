#!/bin/sh
# Prints one hash for the whole working tree (tracked changes and untracked files, committed or not).
# The gate stamps its receipt with it; the Claude Stop hook compares it to tell a fresh receipt from a stale one.
cd "$(git rev-parse --show-toplevel)" || exit 2
idx=$(mktemp)
cp "$(git rev-parse --git-path index)" "$idx" 2>/dev/null
GIT_INDEX_FILE=$idx git add -A >/dev/null 2>&1
GIT_INDEX_FILE=$idx git write-tree
rm -f "$idx"
