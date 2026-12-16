# 0001 Agent setup: one contract, guided not enforced, a lead that routes and escalates

Status: Accepted
Date: <YYYY-MM-DD when you adopt this template>

## Context

Several coding agents (Claude Code, Codex, Gemini CLI, Copilot) work in one repo, often at once, across sessions that end without warning. Without a shared setup each tool kept its own instructions, state drifted, finished work was not provable, expensive models did cheap work, and a stuck agent either looped or stopped the whole run.

## Decision

- **One contract.** `AGENTS.md` is the only instruction file; `CLAUDE.md` imports it, Gemini reads it through its settings.
- **State in files, not chat.** `STATE.md` (board, under 30 lines) and one `tasks/T-NNN-*.md` per task (Contract, Log, Handoff) on one branch, `STATE_BRANCH`.
- **Enforce safety, guide quality.** Scripts and hooks refuse only what hurts if done once: pushes and protected-branch commits without a yes, deploys and remote shells, secrets, edits to applied migrations, killing shared build daemons. Code style, comments and test shape are guides and reviewer notes, never blocks.
- **Proof by receipt.** `gate.sh` writes `build/agent-receipt.md` with a tree stamp; `push.sh` refuses without a green receipt for the same tree.
- **A lead that routes.** One Opus lead writes Contracts and merges; Haiku scouts and verifies; Sonnet builds in its own worktree; a fresh Opus reviews.
- **Escalation by kind, one rung, once.** Every blocker names its kind; a stuck model hands its Handoff one model up; a stuck Opus goes to the product owner.

## Consequences

- Any agent can continue any task cold from the files.
- Hooks rarely fire, so agents do not learn to work around them.
- Quality depends on the guides and the reviewer; a repeated review finding must become a guide change.
- The lead must run from a checkout of `STATE_BRANCH`, or it follows old rules.

## Alternatives considered

- **Enforce quality with hooks** (lint blocks, comment bans): agents spent their turns satisfying the hook instead of the task and found ways around it. Rejected.
- **One instruction file per tool:** drifted within weeks. Rejected.
- **One big agent doing everything:** cheap to set up, but expensive per token and no fresh eyes on review. Rejected.
