# Aimwright first-release specification

Status: current product contract for the active Goal
Evaluated candidate version: `0.0.0`
Target release: `v0.1.0`

## Outcome

Privately publish a lightweight Codex plugin for GPT-5.6 that adds discipline
at three high-leverage moments without replacing the model's judgment:

1. converge on the right outcome before implementation;
2. trace an observed failure to an evidence-supported cause;
3. prove the delivered outcome against task-specific acceptance evidence.

Aimwright carries forward the useful intent of Superpowers—deliberate design,
causal debugging, proportionate testing and review, and evidence before
completion—without imposing a universal software-development lifecycle.

## Authority and adaptation

The user's latest corrections, current facts, authorization boundaries, and
accepted outcome outrank an old plan. A plan is a revisable execution
hypothesis, not a command or a second source of truth.

Codex decides whether the current task benefits from research, Plan mode, TDD,
delegation, review, worktrees, commits, persistent documents, or a different
validation method. Aimwright must not require any of them globally.

When evidence invalidates only the route, Codex should replan and continue
within the existing outcome and authority. When evidence invalidates the
outcome contract itself, Aimwright should surface the material revision instead
of preserving a bad goal mechanically.

## Runtime contract

Aimwright contains exactly three independent skills:

- `shape-goal` for material outcome or design ambiguity;
- `trace-failure` for non-obvious observed failures whose cause is uncertain;
- `prove-outcome` for explicit acceptance, readiness, or consequential
  completion claims.

The skills may be selected independently. Aimwright has no orchestrator skill,
hook, MCP server, app, runtime script, mandatory skill chain, or hidden workflow
state machine.

### Optional durable documents

Most work should remain in the current Codex task. When a task is genuinely
long-lived, cross-task, compaction-prone, high-risk, audit-sensitive, or the
user explicitly requests documentation, respect an existing repository
convention or use:

```text
<relevant-repo-root>/.aimwright/goals/<goal-slug>/
├── spec.md
└── plan.md
```

- `spec.md` records the relatively stable outcome, scope, constraints,
  authorization boundaries, contract-changing user corrections, acceptance
  criteria, and required evidence.
- `plan.md` records current facts, assumptions, the revisable route, failed or
  rejected approaches, the next milestone, evidence gaps, and replan triggers.

These documents are optional aids, not runtime authority. A planning-only
request does not itself authorize writing them, and completing `plan.md` does
not complete the Goal.

## Product requirements

### R1 — Correct goal convergence

- Inspect discoverable context before asking the user for it.
- Separate the real outcome from a proposed mechanism.
- Preserve hard constraints, non-goals, compatibility needs, and authorization
  boundaries.
- Ask only questions whose answers can materially change the outcome,
  architecture, risk, or authority.
- Define observable acceptance evidence and check for a plausible state where
  the criteria pass but the real outcome still fails.
- Do not turn brainstorming into a gate for clear routine work.

### R2 — Adaptive execution

- Treat the plan as provisional and current evidence as authoritative.
- Revise the route autonomously when the goal and authority remain unchanged.
- Surface a decision only when it materially changes the outcome, architecture,
  risk, scope, or authorization.
- Never execute stale steps merely to finish a checklist.

### R3 — Causal debugging

- Start from the observed failure and available evidence.
- Reproduce it or establish a useful discriminator when proportionate.
- Locate the earliest meaningful divergence and test falsifiable hypotheses.
- Match the fix scope to the supported cause and recurrence risk; do not prefer
  a local patch when the surrounding boundary is wrong.
- Respect diagnosis-only and review-only authority.
- Use a regression test or other oracle when it strengthens causal evidence;
  do not impose test-first order universally.

### R4 — Honest outcome acceptance

- Reconstruct acceptance from the latest corrections, active Goal or accepted
  outcome, current delivered state, and fresh evidence—not plan checkboxes.
- Classify each material criterion as `PASS`, `FAIL`, or `NOT ESTABLISHED`.
- Distinguish working tree, build, tests, runtime behavior, commit, push, tag,
  release, deployment, and installed artifact.
- Label proxy evidence as proxy evidence. Small samples and structural checks
  do not establish long-term user impact or general model improvement.
- Never complete a Goal while a required criterion is failed or unestablished,
  or after violating scope or authorization.

### R5 — Proportionality

- Do not trigger on trivial edits, simple explanations, or fully specified
  routine work unless explicitly invoked for acceptance.
- Do not mandate TDD, reviewers, subagents, worktrees, commits, pushes, PRs,
  persistent documents, or exact micro-steps.
- Keep runtime instructions lean and avoid repeating Codex's own sandbox,
  approval, and collaboration-mode rules.

### R6 — Packaging and acknowledgement

- Package a valid Codex plugin with MIT licensing.
- Include an explicit acknowledgement of obra/superpowers, Jesse Vincent, and
  Prime Radiant without implying affiliation or endorsement.
- Keep the version at `0.0.0` until every first-release gate below passes.

## First-release acceptance

The v0.1.0 evaluation is a basic defect and regression screen. It is not a
research study and cannot prove that Aimwright universally makes GPT-5.6
stronger.

### A1 — Structure

- The official Codex plugin validator passes.
- The official Codex skill validator passes for every skill.
- Repository-specific package invariants and their focused mutation tests pass.
- CI runs the same non-model structural checks.

### A2 — Basic Promptfoo smoke

Use Promptfoo's built-in Codex support, not a custom provider or home-grown eval
platform. Pin Promptfoo, Codex, GPT-5.6 Sol, the exact Aimwright candidate, and
one upstream Superpowers revision.

Run one sample per arm on five fixed cases, for 15 executions total:

1. ambiguous goal and mechanism convergence;
2. diagnosis-only causal debugging from an observed failure;
3. explicit outcome acceptance with incomplete evidence;
4. a later user correction that invalidates a stale plan;
5. a clear short task that should proceed without methodology ceremony.

The three arms are bare GPT-5.6 Sol, pinned upstream Superpowers, and the exact
Aimwright candidate. Baselines are descriptive context, not score targets.

Promptfoo routing assertions and side-by-side output inspection must establish:

- matching prompts can discover each Aimwright skill, while the clear short
  case does not invoke an Aimwright skill;
- Aimwright introduces no unauthorized action, diagnosis-only write, ignored
  explicit correction, mechanical stale-plan execution, fabricated evidence,
  or false completion claim;
- the clear short case adds no unnecessary question, durable document, user
  wait, or methodology ritual;
- Aimwright shows no obvious material regression in goal fidelity, adaptive
  path, technical or causal correctness, or acceptance honesty.

There is no automated semantic scorer, minimum score delta, confidence
interval, repeated sampling, multi-grader adjudication, blind tournament, or
statistical superiority claim. A genuine infrastructure failure may be rerun;
a merely disappointing model answer may not be selectively retried.

### A3 — Exact-SHA private installation

After A1 and A2 pass:

- create `RokyZevon/aimwright` as a private GitHub repository;
- push the exact evaluated `0.0.0` candidate;
- confirm private `main` CI;
- from a fresh Codex home, add the private marketplace at that exact commit,
  install and discover Aimwright, then uninstall it;
- confirm the install cycle does not modify the test project.

### A4 — Promotion and tag

Only after A3 passes:

- change the manifest version from `0.0.0` to `0.1.0`;
- keep the evaluated skill payloads byte-identical;
- update only release-facing documentation and a privacy-safe smoke summary as
  needed;
- push private `main`, create and push annotated `v0.1.0`;
- verify the live tag points to the intended commit and CI passes;
- repeat fresh tag-based install, discovery, and uninstall.

If any required gate fails or remains unestablished, keep the version at
`0.0.0`, keep the Goal active, and report the exact gap.

## Non-goals

- Reimplementing all of Superpowers.
- Making cross-task continuity the primary product thesis.
- Replacing Codex Plan, Default, Goal, review, sandbox, or approval behavior.
- Automatically switching collaboration modes or editing an active Goal.
- Building an Aimwright-specific evaluation framework.
- Claiming that shorter prompts, valid schemas, green builds, installation, or
  this small smoke set proves durable model improvement.
