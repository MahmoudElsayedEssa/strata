#!/bin/sh
# One-time setup per clone: install the git guards. Safe to rerun.
cd "$(git rev-parse --show-toplevel)" || exit 2
hooks=$(git rev-parse --git-common-dir)/hooks
mkdir -p "$hooks"
for h in pre-push pre-commit; do cp "scripts/git-hooks/$h" "$hooks/$h"; chmod +x "$hooks/$h"; done
echo "git guards installed in $hooks"
command -v python >/dev/null || echo "WARNING: python not found (usage.py and junit-summary.py need it)"
