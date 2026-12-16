export const meta = {
  name: 'step-pipeline',
  description: 'Build one task step, verify it with the gate, review it, and loop the findings back (at most 2 rounds each)',
  whenToUse: 'The lead has written the step brief and Contract in the task file. args: {task: "T-NNN", step: "<n>", base: "<task branch>", branch: "<step branch>", repo: "<folder name prefix for worktrees>"}',
  phases: [
    { title: 'Build', detail: 'implementer (Sonnet) in the step worktree, its own tests only; one Opus rescue when stuck' },
    { title: 'Verify', detail: 'verifier (Haiku) runs the gate once per round: the only run of the suite' },
    { title: 'Review', detail: 'reviewer (Opus), never the writer, runs nothing' },
  ],
}

// The builder does not run the gate, so a first red gate is ordinary: three fix rounds before the Opus rescue.
const MAX_GATE_FIXES = 3
const MAX_REVIEW_ROUNDS = 2

const { task, step, base, branch } = args || {}
if (!task || !step || !base || !branch) throw new Error('args needs task, step, base and branch')
const worktree = `../${(args && args.repo) || 'repo'}-${branch.replace(/[^A-Za-z0-9._-]/g, '-')}`

const BUILD = {
  type: 'object',
  properties: {
    status: { type: 'string', enum: ['DONE', 'CHECKPOINT', 'BLOCKED'] },
    sha: { type: 'string', description: 'git rev-parse HEAD of the step branch' },
    summary: { type: 'string', description: 'what changed, at most 80 words' },
    kind: { type: 'string', enum: ['needs-stronger-model', 'needs-decision', 'needs-person', 'contract-wrong', 'environment'], description: 'when BLOCKED' },
    reason: { type: 'string', description: 'why, when CHECKPOINT or BLOCKED; what was tried' },
  },
  required: ['status', 'sha', 'summary'],
}
const GATE = {
  type: 'object',
  properties: {
    green: { type: 'boolean' },
    sha: { type: 'string', description: 'git rev-parse HEAD of the step worktree, read by the verifier' },
    failures: { type: 'array', items: { type: 'string' }, description: 'failed commands, NEW FAILURE lines, unbacked claims; exact text' },
    flaky: { type: 'array', items: { type: 'string' }, description: 'FLAKY lines of the receipt, exact text; empty when there are none' },
  },
  required: ['green', 'sha', 'failures'],
}
const REVIEW = {
  type: 'object',
  properties: {
    verdict: { type: 'string', enum: ['merge-ready', 'bounced', 'blocked'] },
    reviewedSha: { type: 'string' },
    findings: { type: 'array', items: { type: 'string' }, description: 'R<n> [blocking|should|nit] path:line - problem - direction' },
    intent: { type: 'string', description: 'matches | differs: <how> | unconfirmed | none in the task file' },
    kind: { type: 'string', enum: ['needs-decision', 'needs-person', 'contract-wrong'], description: 'when blocked' },
  },
  required: ['verdict', 'reviewedSha', 'findings', 'intent'],
}

const where = `Task file: tasks/${task}-*.md, step ${step}. Base branch: ${base}. Step branch: ${branch}. Worktree: ${worktree} (relative to the main checkout).`
const ownTests = 'Run only your own tests (TEST_SOME_CMD with their names); the next stage runs the gate, once. Commit everything before you return.'

let rescued = false
const flaky = new Set()

function build(feedback) {
  const start = feedback
    ? `Continue in the existing worktree. Fix every item below in this one run and rerun only the tests they touch. An item about a test and code this step did not touch is not yours: leave it and return BLOCKED with kind environment and the evidence.\n${feedback.join('\n')}`
    : `Create the worktree if it does not exist: git worktree add -b ${branch} ${worktree} ${base} (or without -b if the branch exists). Then implement the step.`
  return agent(`${where}\n${start}\n${ownTests}\nReturn status, the step branch HEAD sha and a short summary; when BLOCKED, its kind.`, {
    agentType: 'implementer', phase: 'Build', label: feedback ? `fix ${task}/${step}` : `build ${task}/${step}`, schema: BUILD,
  })
}

function rescue(why) {
  rescued = true
  log(`escalating ${task}/${step} to Opus: ${why[0] || 'stuck'}`)
  return agent(
    `${where}\nYou are the rescue builder (one rung up from Sonnet). Read the task Handoff and Progress Log first: what was tried and why it failed. Then find the cause and fix it in the existing worktree. Do not repeat the attempts already logged. If it is not a model problem, return BLOCKED with the right kind.\nWhy you were called:\n${why.join('\n')}\n${ownTests}\nReturn status, sha, summary; when BLOCKED, its kind.`,
    { agentType: 'implementer', model: 'opus', phase: 'Build', label: `rescue ${task}/${step}`, schema: BUILD },
  )
}

const needsRescue = (built) => built?.status === 'BLOCKED' && built.kind === 'needs-stronger-model' && !rescued

async function verify() {
  const gate = await agent(`${where}\nRun the gate for base ${base} in the worktree, once, as your instructions say. Report green, the worktree's git rev-parse HEAD as sha, every failure line exactly, and every FLAKY line.`, {
    agentType: 'verifier', phase: 'Verify', label: `gate ${task}/${step}`, schema: GATE,
  })
  for (const line of gate?.flaky || []) flaky.add(line)
  if (gate?.flaky?.length) log(`flaky, passed when rerun alone: ${gate.flaky.join('; ')}`)
  return gate
}

const review = (round, open) => agent(
  `${where}\nReview round ${round}. Diff: git diff ${base}...${branch}.` + (open.length ? `\nCheck these earlier findings first:\n${open.join('\n')}` : ''),
  { agentType: 'reviewer', phase: 'Review', label: `review ${task}/${step} r${round}`, schema: REVIEW },
)

async function buildUntilGreen(feedback) {
  let built = await build(feedback)
  for (let fixes = 0; ; fixes++) {
    if (needsRescue(built)) built = await rescue([built.reason || built.summary])
    if (!built || built.status !== 'DONE') return { built, gate: null }
    const gate = await verify()
    if (!gate) return { built, gate: null }
    if (gate.green) return { built, gate }
    if (fixes >= MAX_GATE_FIXES) {
      if (rescued) { log(`gate still red after ${MAX_GATE_FIXES} fixes and a rescue`); return { built, gate } }
      log(`gate still red after ${fixes} fixes`)
      built = await rescue(gate.failures)
      continue
    }
    log(`gate red (${gate.failures.length}), fix ${fixes + 1}`)
    built = await build(gate.failures)
  }
}

let { built, gate } = await buildUntilGreen(null)
let verdict = null
let findings = []
for (let round = 1; built?.status === 'DONE' && gate?.green && round <= MAX_REVIEW_ROUNDS; round++) {
  verdict = await review(round, findings)
  if (!verdict || verdict.verdict !== 'bounced') break
  findings = verdict.findings
  log(`review bounced with ${findings.length} findings`)
  if (round === MAX_REVIEW_ROUNDS) break
  ;({ built, gate } = await buildUntilGreen(findings))
}

// The builder's sha is its own claim. Merge only the commit the verifier read from the worktree and the reviewer reviewed.
const same = (a, b) => !!a && !!b && a.length >= 7 && b.length >= 7 && (a.startsWith(b) || b.startsWith(a))
const verifiedSha = gate?.sha
const mergeReady = verdict?.verdict === 'merge-ready' && !!gate?.green && same(verdict.reviewedSha, verifiedSha) && same(built?.sha, verifiedSha)
return {
  task, step, branch, worktree,
  outcome: mergeReady ? 'merge-ready' : built?.status !== 'DONE' ? built?.status || 'FAILED' : !gate?.green ? 'gate-red' : verdict?.verdict || 'not-reviewed',
  sha: mergeReady ? verifiedSha : built?.sha,
  summary: built?.summary,
  kind: verdict?.verdict === 'blocked' ? verdict.kind : built?.kind,
  reason: built?.reason,
  intent: verdict?.intent,
  escalated: rescued,
  gateFailures: gate?.failures || [],
  flaky: [...flaky],
  findings: verdict?.findings || [],
}
