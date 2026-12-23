---
name: in-your-own-words
description: Restate, in plain words, what the product owner wants and the problem behind it, before any work starts. Use when they type /in-your-own-words, when their request starts a new task, or when it can be read in two ways that would be built differently. Not for a small clear request, and never in a builder, verifier, reviewer or other subagent.
---

Only a session that talks to the product owner uses this. An agent working from a task file has a Contract: when that is unclear it returns `BLOCKED: contract-wrong` and asks nobody.

Say back what you understood before you do anything. In this answer read nothing and run nothing, except one quick look at `STATE.md` or the named task file when you need it to know what the request is about.

Write in the language the product owner wrote in, in short, plain sentences. At most 10 lines:

1. **Goal:** what they want to have at the end, in one sentence.
2. **Problem:** what goes wrong today and for whom.
3. **Done looks like:** what they will see or be able to do when it is finished, and where it must work for real (the real target) with anything there that would make it unusable (their only environment, device or account), as a question when you do not know.
4. **Not included:** what you will leave alone, as far as you can tell.
5. **Rules it touches:** only the ones from `AGENTS.md` that apply, including any that need their yes.
6. **Guesses:** each thing you are not sure of, as a question with the answer you would pick. When it matters here and `AGENTS.md` does not say: how much data or how many users, how fast, and who may see private data.

End with one line: "Is this right?" Then wait. A correction replaces your version: say back only the part that changed.
