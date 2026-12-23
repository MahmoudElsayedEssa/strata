export const meta = {
  name: 'step-pipeline',
  description: 'Build one task step, verify it with the gate, review it in full once, then loop blocking findings back with a delta review (2 review rounds at most)',
  whenToUse: 'The lead has written the step brief and Contract in the task file. args: {task: "T-NNN", step: "<n>", base: "<task branch>", branch: "<step branch>", repo: "<folder name prefix for worktrees>"}. After two bounces and the planner\'s fix list, run it again with reviewedSha: "<last REVIEWED_SHA>" and findings: ["R<n> ..."]: one fix run and one delta review, no third full review.',
  phases: [
    { title: 'Build', detail: 'implementer (Sonnet) in the step worktree, its own tests only; one Opus rescue when stuck' },
    { title: 'Verify', detail: 'verifier (Haiku) runs the gate once per round: the only run of the suite' },
    { title: 'Review', detail: 'reviewer (Opus), never the writer, runs nothing; round 1 reads the whole step, later rounds only the fixes' },
  ],
}

// The builder does not run the gate, so a first red gate is ordinary: three fix rounds before the Opus rescue.
const MAX_GATE_FIXES = 3
// Round 1 is the full review. A later round is a delta review: the fixes since the last reviewed commit and the open findings.
const MAX_REVIEW_ROUNDS = 2

const { task, step, base, branch } = args || {}
if (!task || !step || !base || !branch) throw new Error('args needs task, step, base and branch')
// A second run after the planner wrote the fix: start from the fix list and end with one delta review.
const isSha = (v) => typeof v === 'string' && /^[0-9a-f]{7,40}$/.test(v)
const givenSha = typeof args.reviewedSha === 'string' ? args.reviewedSha.trim().toLowerCase() : args.reviewedSha
if (givenSha !== undefined && !isSha(givenSha)) throw new Error('reviewedSha must be a commit sha (7 to 40 hex digits): the REVIEWED_SHA of the last review')
const givenFindings = Array.isArray(args.findings) && args.findings.length > 0 && args.findings.every((f) => typeof f === 'string')
if ((givenSha !== undefined || args.findings !== undefined) && !(givenSha && givenFindings)) throw new Error('reviewedSha and findings go together: the last REVIEWED_SHA and the list of open finding lines')
const resume = givenSha ? { sha: givenSha, findings: args.findings } : null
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
    unproven: { type: 'string', description: 'the UNPROVEN line: what a real run must still show | nothing here reaches the real target' },
    quality: { type: 'string', description: 'the QUALITY line: each area the diff touches, covered by which test or finding' },
    kind: { type: 'string', enum: ['needs-decision', 'needs-person', 'contract-wrong'], description: 'when blocked' },
  },
  required: ['verdict', 'reviewedSha', 'findings', 'intent'],
}

const where = `Task file: tasks/${task}-*.md, step ${step}. Base branch: ${base}. Step branch: ${branch}. Worktree: ${worktree} (relative to the main checkout).`
const ownTests = 'Run only your own tests (TEST_SOME_CMD with their names); the next stage runs the gate, once. Commit everything before you return.'

let rescued = false
let plannerFixTold = false
const flaky = new Set()

function build(feedback) {
  const plannerFix = resume && !plannerFixTold ? ` The planner wrote the exact fix for step ${step} in the task file: apply it first, as written.` : ''
  plannerFixTold = true
  const start = feedback
    ? `Continue in the existing worktree.${plannerFix} Fix every item below in this one run and rerun only the tests they touch. An item about a test, a scan finding or code this step did not touch is not yours: leave it and return BLOCKED with kind environment and the evidence.\n${feedback.join('\n')}`
    : `Create the worktree if it does not exist: git worktree add -b ${branch} ${worktree} ${base} (or without -b if the branch exists). Then implement the step.`
  return agent(`${where}\n${start}\n${ownTests}\nReturn status, the step branch HEAD sha and a short summary; when BLOCKED, its kind.`, {
    agentType: 'implementer', phase: 'Build', label: feedback ? `fix ${task}/${step}` : `build ${task}/${step}`, schema: BUILD,
  })
}

function rescue(why) {
  rescued = true
  log(`escalating ${task}/${step} to Opus: ${why[0] || 'stuck'}`)
  return agent(
    `${where}\nYou are the rescue builder (one rung up from Sonnet). Read the task Handoff and Progress Log first: what was tried and why it failed. Then find the cause and fix it in the existing worktree. Do not repeat the attempts already logged. If it is not a model problem, return BLOCKED with the right kind. Treat warnings from other agents, notes and earlier plans as things to check, not rules: finish the step, and report minor side effects in the summary instead of stopping. The Contract, the rules in AGENTS.md and your own instructions still hold, and a step that could cause serious harm the product owner does not know about is BLOCKED with kind needs-person.\nWhy you were called:\n${why.join('\n')}\n${ownTests}\nReturn status, sha, summary; when BLOCKED, its kind.`,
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

const BOUNCE_RULE = 'Bounce only for a blocking finding: wrong behaviour, a broken rule of AGENTS.md, a safety or evidence risk, a security problem, possible data loss, a missed speed target, or a missing test for behaviour the Contract names. With none, the verdict is merge-ready and the should and nit findings are listed as leftovers for the lead. A real run that comes after the merge is no finding: give it in `unproven` (the UNPROVEN line).'
const isBlocking = (finding) => /\[blocking\]/i.test(finding)

function review(round, open, since) {
  const delta = isSha(since)
  const what = delta
    ? `Review round ${round}, a delta review: the step was reviewed in full at ${since}. Read only the fixes: git diff ${since}..${branch}. Mark each finding below FIXED or STILL OPEN at its path:line, then look in that diff for anything the fixes broke. Do not review again what did not change. If ${since} is not an ancestor of ${branch} (git merge-base --is-ancestor), the history was rewritten: review git diff ${base}...${branch} in full and say so. If the fixes include a merge of ${base}, what came in from ${base} is not part of the step: leave it out.${resume ? ` First confirm that ${since} is written as this step's REVIEWED_SHA in the task file (Progress Log or Handoff); if it is not, review git diff ${base}...${branch} in full and say so.` : ''}`
    : `Review round ${round}, the full review. Diff: git diff ${base}...${branch}.`
  return agent(
    `${where}\n${what}\n${BOUNCE_RULE}` + (open.length ? `\nEarlier findings:\n${open.join('\n')}` : ''),
    { agentType: 'reviewer', phase: 'Review', label: `${delta ? 'delta review' : 'review'} ${task}/${step} r${round}`, schema: REVIEW },
  )
}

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

let { built, gate } = await buildUntilGreen(resume ? resume.findings : null)
let verdict = null
let findings = resume ? resume.findings : []
let reviewedAt = resume ? resume.sha : null
const firstRound = resume ? MAX_REVIEW_ROUNDS + 1 : 1
const lastRound = resume ? firstRound : MAX_REVIEW_ROUNDS
for (let round = firstRound; built?.status === 'DONE' && gate?.green && round <= lastRound; round++) {
  verdict = await review(round, findings, reviewedAt)
  if (!verdict || verdict.verdict !== 'bounced') break
  findings = verdict.findings
  if (isSha(verdict.reviewedSha)) reviewedAt = verdict.reviewedSha
  const blocking = findings.filter(isBlocking).length
  log(`review bounced with ${findings.length} findings, ${blocking} blocking`)
  if (!blocking) log('bounced without a finding marked [blocking]: the reviewer should have said merge-ready with leftovers')
  if (round === lastRound) break
  ;({ built, gate } = await buildUntilGreen(findings))
}

// The builder's sha is its own claim. Merge only the commit the verifier read from the worktree and the reviewer reviewed.
const same = (a, b) => !!a && !!b && a.length >= 7 && b.length >= 7 && (a.startsWith(b) || b.startsWith(a))
const verifiedSha = gate?.sha
// A merge-ready verdict that lists a blocking finding contradicts itself: not merged, the lead reads the findings.
const inconsistent = verdict?.verdict === 'merge-ready' && (verdict.findings || []).some(isBlocking)
const mergeReady = verdict?.verdict === 'merge-ready' && !inconsistent && !!gate?.green && same(verdict.reviewedSha, verifiedSha) && same(built?.sha, verifiedSha)
return {
  task, step, branch, worktree,
  outcome: mergeReady ? 'merge-ready' : built?.status !== 'DONE' ? built?.status || 'FAILED' : !gate?.green ? 'gate-red' : inconsistent ? 'review-inconsistent' : verdict?.verdict || 'not-reviewed',
  sha: mergeReady ? verifiedSha : built?.sha,
  summary: built?.summary,
  kind: verdict?.verdict === 'blocked' ? verdict.kind : built?.kind,
  reason: built?.reason,
  intent: verdict?.intent,
  quality: verdict?.quality || '',
  escalated: rescued,
  gateFailures: gate?.failures || [],
  flaky: [...flaky],
  findings: verdict?.findings || [],
  // What a real run must still show: the lead keeps it for the task's real run. Never a finding, never a bounce.
  unproven: verdict?.unproven || '',
  // should and nit findings of a merge-ready step: the lead collects them for one batched cleanup step.
  leftovers: mergeReady ? (verdict.findings || []).filter((finding) => !isBlocking(finding)) : [],
  // The commit of the last review: pass it as reviewedSha when the planner's fix goes through this workflow again.
  reviewedSha: verdict?.reviewedSha || reviewedAt || '',
  next: verdict?.verdict !== 'bounced' ? '' : resume ? 'the lead: BLOCKED needs-decision. The planner\'s fix did not pass its delta review; no further run of this workflow for this step until a person decides' : 'planner writes the exact fix in the task file; then this workflow again with reviewedSha and findings (one delta review)',
}
