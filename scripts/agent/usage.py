"""Token usage of Claude Code sessions in this repository, from the local session logs.

Usage: python scripts/agent/usage.py [--days N] [--top N] [--check]
Reads ~/.claude/projects/*<project>*/ (main sessions, worktree sessions and their subagents).
<project> is PROJECT from scripts/agent/config.sh, or --project.
Counts each API message once. "read" is input served from the prompt cache (cheap);
"new" is input written to the cache or sent uncached (full price).
"est $" is what the tokens cost at the API list prices in PRICES below; on a subscription
it is a way to compare models and steps, not a bill.
Steps: a message belongs to a step when its git branch is a step branch (<task>--s<n>),
or when it is from a subagent whose brief names one (a verifier or reviewer run by the lead).
The rest is split by session: lead (it ran /autopilot), builder (it ran /step on a branch
with another name), other work.
"""
import argparse
import collections
import datetime
import json
import pathlib
import re
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")

# USD per million tokens: input, output, cache read. Update when prices change.
# ponytail: one flat price per model; add tiers (long prompts, batch) if they start to matter.
PRICES = {
    "fable-5-2": (8, 40, 0.20), "fable-5": (10, 50, 1.0),
    "opus-5-6": (4, 20, 0.20), "opus-5-5": (4, 20, 0.20), "opus-5": (5, 25, 0.5), "opus-4": (5, 25, 0.5),
    "sonnet-5-6": (2, 10, 0.10), "sonnet-5-5": (2, 10, 0.10), "sonnet-5": (2, 10, 0.2), "sonnet-4": (3, 15, 0.3),
    "haiku-5-5": (0.10, 0.50, 0.01), "haiku-4": (1, 5, 0.1),
}
STEP = re.compile(r"[\w./-]+--s\d+\w*")


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--project", default=config_project())
    parser.add_argument("--check", action="store_true", help="run the self-check and exit")
    return parser.parse_args()


def config_project():
    cfg = pathlib.Path(__file__).with_name("config.sh")
    for line in cfg.read_text(encoding="utf-8").splitlines() if cfg.exists() else []:
        if line.startswith("PROJECT="):
            return line.split("=", 1)[1].split("#")[0].strip().strip('"')
    return pathlib.Path.cwd().name


def log_files(name):
    root = pathlib.Path.home() / ".claude" / "projects"
    for project in root.glob(f"*{name}*"):
        for path in project.rglob("*.jsonl"):
            session = path.relative_to(project).parts[0].removesuffix(".jsonl")
            yield path, session, "subagents" in path.parts


def entries(path):
    for line in path.open(encoding="utf-8", errors="ignore"):
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def cost(model, usage):
    """Estimated USD for one message; None when the model has no price."""
    name = model.removeprefix("claude-")
    key = max((k for k in PRICES if name.startswith(k)), key=len, default=None)
    if key is None:
        return None
    price_in, price_out, price_read = PRICES[key]
    written = usage.get("cache_creation_input_tokens", 0)
    hour = (usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens", 0)
    # A cache write costs 1.25x input for the 5-minute cache and 2x for the 1-hour cache.
    tokens_in = usage.get("input_tokens", 0) + 1.25 * (written - hour) + 2 * hour
    return (tokens_in * price_in + usage.get("output_tokens", 0) * price_out
            + usage.get("cache_read_input_tokens", 0) * price_read) / 1e6


def step_in(text):
    """The step branch named in text, or ''. 'git diff base...task--s1' gives 'task--s1'. A step worktree
    folder ('../proj-t-1-x--s2') gives its branch ('t-1/x--s2'), so a step is counted once, not per spelling.
    A brief that names one folder '.claude/worktrees/s7m2' and 'task T-001' gives 'T-001--s7m2'."""
    match = STEP.search(text)
    if not match:
        folders, tasks = set(re.findall(r"worktrees/s(\d+\w*)", text)), set(re.findall(r"\btask (T-\d+)\b", text, re.IGNORECASE))
        return f"{tasks.pop()}--s{folders.pop()}" if len(folders) == 1 and len(tasks) == 1 else ""
    step = match.group(0).split("..")[-1].lstrip(".").removeprefix("origin/")
    folder = re.fullmatch(r"(?:.*/)?[^/]+?-(t-\d+)-(.+)", step, re.IGNORECASE)
    return f"{folder.group(1)}/{folder.group(2)}" if folder else step


def brief_and_role(path):
    """For a subagent log: the step its brief names, and its agent type."""
    meta = path.with_suffix(".meta.json")
    role = json.loads(meta.read_text(encoding="utf-8")).get("agentType", "subagent") if meta.exists() else "subagent"
    for entry in entries(path):
        if entry.get("type") == "user":
            return step_in(json.dumps((entry.get("message") or {}).get("content", ""))), role
    return "", role


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="ignore")


def merged(step, merge_subjects):
    """'yes' when the step is in its task branch, 'no' when it exists and is not, '?' when the branch is gone."""
    task = step.rsplit("--s", 1)[0]
    code = git("merge-base", "--is-ancestor", step, task).returncode
    if code == 0 or step in merge_subjects:
        return "yes"
    return "no" if code == 1 else "?"


def bucket(skills):
    """Which kind of session spent tokens that belong to no step, from the skills it ran."""
    return "lead" if "autopilot" in skills else "builder" if "step" in skills else "other"


def check():
    assert bucket({"autopilot", "step"}) == "lead" and bucket({"step", "verify"}) == "builder" and bucket(set()) == "other"
    assert step_in("Diff: git diff t-1/x...origin/t-1/x--s2a.") == "t-1/x--s2a"
    assert step_in("cd ../my-app-t-1-x--s2 && ls") == "t-1/x--s2" and step_in("t-1/x--s2") == "t-1/x--s2"
    assert step_in("Verify step 7m-2 of task T-001 in /repo/.claude/worktrees/s7m2: run the gate") == "T-001--s7m2"
    assert step_in("nine steps of task T-001, each in .claude/worktrees/s<step>") == ""
    assert step_in("task T-001: worktrees/s7a and worktrees/s7b") == "" and step_in("see T-002; worktrees/s7a") == ""
    assert step_in("no step here") == "" and STEP.fullmatch("t-1/x--s10") and not STEP.fullmatch("main")
    usage = {"input_tokens": 1e6, "output_tokens": 1e6, "cache_read_input_tokens": 1e6,
             "cache_creation_input_tokens": 2e6, "cache_creation": {"ephemeral_1h_input_tokens": 1e6}}
    assert abs(cost("claude-opus-5-5", usage) - (4 * (1 + 1.25 + 2) + 20 + 0.20)) < 1e-9
    assert cost("claude-sonnet-5-5", {"input_tokens": 1e6}) == 2 and cost("claude-sonnet-5", {"output_tokens": 1e6}) == 10
    assert cost("claude-opus-5-6", {"cache_read_input_tokens": 1e6}) == 0.20 and cost("claude-sonnet-5-6", {"cache_read_input_tokens": 1e6}) == 0.10
    assert cost("some-other-model", usage) is None
    print("usage.py self-check passed")


def main():
    args = parse_args()
    if args.check:
        return check()
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=args.days)).isoformat()
    seen = set()
    by_model = collections.defaultdict(collections.Counter)
    by_session = collections.defaultdict(collections.Counter)
    by_step = collections.defaultdict(collections.Counter)
    runs = collections.defaultdict(set)
    loose = collections.defaultdict(collections.Counter)
    skills = collections.defaultdict(set)
    per_run = collections.defaultdict(collections.Counter)  # a run is one log file: a session or a subagent
    run_of = {}
    for path, session, is_subagent in log_files(args.project):
        brief, role = brief_and_role(path) if is_subagent else ("", "builder")
        run_of[path] = (role if is_subagent else None, session)
        for entry in entries(path):
            skills[session].add(entry.get("attributionSkill"))
            message = entry.get("message") or {}
            usage = message.get("usage")
            if entry.get("type") != "assistant" or not usage or entry.get("timestamp", "") < since:
                continue
            message_id = message.get("id") or entry.get("uuid")
            if message_id in seen:
                continue
            seen.add(message_id)
            model = message.get("model", "?")
            usd = cost(model, usage)
            counts = collections.Counter(
                read=usage.get("cache_read_input_tokens", 0),
                new=usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0),
                out=usage.get("output_tokens", 0),
                calls=1,
                usd=usd or 0,
                unpriced=usd is None,
            )
            by_model[model] += counts
            by_session[session] += counts
            run = per_run[path]
            run["start"] = run["start"] or counts["read"] + counts["new"]
            run.update(counts)
            if is_subagent:
                by_session[session]["sub_new"] += counts["new"]
                by_session[session]["sub_read"] += counts["read"]
            branch = entry.get("gitBranch") or ""
            step = branch if STEP.fullmatch(branch) else brief
            if step:
                by_step[step] += counts
                runs[step, role].add(path)
            else:
                loose[session] += counts

    def row(name, c):
        total_in = c["read"] + c["new"]
        hit = f"{100 * c['read'] / total_in:.0f}%" if total_in else "-"
        usd = "?" if c["unpriced"] == c["calls"] else f"{c['usd']:,.2f}"
        return f"{name:<38} {c['calls']:>6} {c['new']:>12,} {c['read']:>14,} {hit:>6} {c['out']:>10,} {usd:>9}"

    header = f"{'':<38} {'calls':>6} {'new input':>12} {'cached input':>14} {'cache':>6} {'output':>10} {'est $':>9}"
    print(f"Claude Code usage in this repo, last {args.days} days ({len(seen)} messages)\n")
    print("By model\n" + header)
    for model, c in sorted(by_model.items(), key=lambda kv: -kv[1]["new"]):
        print(row(model, c))

    by_role = collections.defaultdict(collections.Counter)
    for path, c in per_run.items():
        role, session = run_of[path]
        by_role[role or f"{bucket(skills[session])} session"] += c + collections.Counter(runs=1)
    print("\nBy role (a run is one session or subagent; start = context sent on its first call)")
    print(f"{'':<20} {'runs':>5} {'calls/run':>9} {'start':>7} {'avg ctx':>8} {'$/run':>7} {'est $':>9}")
    for role, c in sorted(by_role.items(), key=lambda kv: -kv[1]["usd"]):
        n = c["runs"]
        print(f"{role:<20} {n:>5} {c['calls'] / n:>9.0f} {c['start'] / n / 1e3:>6.0f}k "
              f"{(c['read'] + c['new']) / c['calls'] / 1e3:>7.0f}k {c['usd'] / n:>7.2f} {c['usd']:>9.2f}")
    print(f"\nTop {args.top} sessions by new input (sub = share from subagents)\n" + header)
    for session, c in sorted(by_session.items(), key=lambda kv: -kv[1]["new"])[: args.top]:
        sub = c["sub_new"] + c["sub_read"]
        share = f"sub {100 * sub / (c['new'] + c['read']):.0f}%" if sub else ""
        print(row(session[:36], c), share)

    if by_step:
        merge_subjects = git("log", "--all", "--merges", "--format=%s").stdout
        print("\nSteps (builds = builder sessions, so 2 means one relay; verify and review = subagent runs)")
        print(f"{'':<38} {'merged':>6} {'builds':>6} {'verify':>6} {'review':>6} {'calls':>6} {'est $':>9}")
        totals = collections.defaultdict(collections.Counter)
        for step, c in sorted(by_step.items()):
            state = merged(step, merge_subjects)
            totals[state] += collections.Counter(steps=1, usd=c["usd"])
            n = {role: len(runs[step, role]) for role in ("builder", "verifier", "reviewer")}
            print(f"{step[:38]:<38} {state:>6} {n['builder']:>6} {n['verifier']:>6} {n['reviewer']:>6} {c['calls']:>6} {c['usd']:>9,.2f}")
        done = totals["yes"]
        if done["steps"]:
            print(f"\nMerged: {done['steps']} steps, ${done['usd']:,.2f}, ${done['usd'] / done['steps']:,.2f} per merged step.")
        for state, label in (("no", "Not merged"), ("?", "Branch gone, merge not found")):
            if totals[state]["steps"]:
                print(f"{label}: {totals[state]['steps']} steps, ${totals[state]['usd']:,.2f}.")

    groups = collections.defaultdict(collections.Counter)
    for session, c in loose.items():
        groups[bucket(skills[session])] += collections.Counter(sessions=1, calls=c["calls"], usd=c["usd"])
    print(f"\nNot tied to a step{'':<27} {'sessions':>8} {'calls':>6} {'est $':>9}")
    labels = {"lead": "Lead (ran /autopilot)", "builder": "Builders on another branch name", "other": "Other work"}
    for key, label in labels.items():
        c = groups[key]
        print(f"{label:<45} {c['sessions']:>8} {c['calls']:>6} {c['usd']:>9,.2f}")
    if any(c["unpriced"] == c["calls"] for c in by_model.values()):
        print("A '?' under est $ means that model has no entry in PRICES.")


if __name__ == "__main__":
    main()
