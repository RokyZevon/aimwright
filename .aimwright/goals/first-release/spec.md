# Aimwright first-release specification

Status: frozen product contract for the `0.0.0` candidate
Target release: `v0.1.0` only after every release gate passes

## Outcome

Create a lightweight Codex plugin that helps GPT-5.6 form the right software
goal, preserve autonomy while pursuing it, and require task-specific evidence
before declaring the outcome complete.

Aimwright should retain the useful intent behind Superpowers—design correction,
causal debugging, proportionate testing and review, and evidence-backed
completion—without imposing a universal methodology pipeline on GPT-5.6.

## Product contract

Aimwright has three narrow intervention points:

1. `shape-goal` helps turn ambiguous or design-heavy work into an outcome,
   constraints, acceptance criteria, and a revisable execution hypothesis.
2. `trace-failure` helps investigate an observed failure from evidence and
   separates diagnosis authority from fix authority.
3. `prove-outcome` maps the current goal and user corrections to fresh evidence
   before any completion, merge-readiness, or release-readiness claim.

Normal implementation remains Codex's responsibility. Aimwright must not create
a parallel execution state machine or force these skills into a chain.

### Goal, Plan, and Default

- An active `/goal` is the outer outcome and completion contract. It can span
  both Codex collaboration modes.
- Plan mode is for investigation, material decisions, acceptance design, and a
  provisional route.
- Default mode is for authorized implementation, adaptive replanning, and
  verification.
- A plan is the best current execution hypothesis, never an immutable command.
  Repository reality, new evidence, and later user corrections can invalidate
  it without invalidating the goal.
- A skill may recommend a transition but must not claim that it switched Codex
  modes. A planning-only request does not authorize implementation.

### Persistent documents

Documents are optional, not a gate. Use them only when the work is long-lived,
cross-task, likely to be compacted, high-risk, audit-sensitive, or explicitly
requested.

Respect an existing repository convention. Otherwise use:

```text
.aimwright/goals/<goal-slug>/
├── spec.md
└── plan.md
```

- `spec.md` is the relatively stable contract: outcome, scope, non-goals,
  constraints, authorization boundaries, accepted user corrections,
  acceptance criteria, and required evidence.
- `plan.md` is disposable and revisable: current facts and assumptions,
  milestones, the next concrete move, evidence gaps, and replan triggers.

Do not create these files for short work. Do not treat plan progress as goal
progress. Do not silently change the spec when new evidence only changes the
route.

## Requirements

### R1 — Correct goal formation

- Inspect enough real context to challenge the initial framing.
- Distinguish outcome, proposed means, hard constraints, non-goals, approval
  boundaries, and acceptance criteria.
- Ask only questions whose answers can materially change the outcome,
  architecture, risk, or authorization.
- Compare alternatives only when real alternatives exist; do not require a
  fixed number of options or section-by-section approval.

### R2 — Adaptive execution

- Preserve the goal contract while allowing the execution hypothesis to change.
- In Default mode, revise the route autonomously when evidence invalidates the
  plan but not the goal or authorization boundary.
- Recommend returning to Plan only for a material goal, architecture, risk, or
  authorization decision.
- Never continue stale steps merely to finish a checklist.

### R3 — Causal debugging

- Begin from an observed failure and available evidence.
- Reproduce or establish a reliable discriminator when proportionate.
- Locate the earliest meaningful divergence and test falsifiable hypotheses.
- Prefer a regression test or reproducer when it provides causal evidence, but
  do not impose test-first mechanics when a different oracle is stronger.
- Do not modify files during diagnosis-only or review-only work.

### R4 — Outcome acceptance

- Reconstruct the acceptance contract from the latest user corrections, active
  goal or accepted outcome, constraints, and current delivered state—not from
  plan checkboxes.
- Classify every material criterion as `PASS`, `FAIL`, or `NOT ESTABLISHED`.
- Use evidence produced after the last change that could invalidate it.
- Distinguish code presence, build success, tests, runtime behavior, commit,
  push, tag, release, and installed artifact; none proves the others.
- Never mark `/goal` complete unless every required criterion passes and there
  is no authorization or scope violation.

### R5 — Proportionality and autonomy

- Do not trigger on trivial edits, simple explanations, or fully specified
  routine work unless explicitly invoked for acceptance.
- Do not mandate TDD, reviewers, subagents, worktrees, commits, pushes, PRs, or
  persistent documents.
- Do not repeat Codex sandbox or approval policy. Preserve explicit user
  boundaries and ask for new authority only when actually required.
- Keep runtime instructions lean and avoid examples that merely restate rules.

### R6 — Packaging and acknowledgement

- Ship as a valid Codex plugin with no hooks, MCP servers, apps, or runtime
  scripts in `v0.1.0`.
- Include MIT licensing and an explicit acknowledgement of obra/superpowers,
  Jesse Vincent, and Prime Radiant without implying endorsement.
- Remain `0.0.0` until behavior, install, and release gates pass.

## Non-goals

- Reimplementing all of Superpowers.
- Improving cross-task continuity as the primary product thesis.
- Replacing Codex Plan, Default, Goal, `/review`, sandbox, or approval behavior.
- Automatically switching collaboration modes or editing an active goal.
- A universal software-development lifecycle or mandatory skill chain.
- Claiming that shorter prompts, schema validity, or successful installation
  alone make GPT-5.6 stronger.

## Release acceptance criteria

`v0.1.0` is allowed only when all of the following are established:

1. The packaged plugin and every skill pass official structural validators,
   repository checks, negative mutation tests, and CI.
2. Trigger tests meet the pre-registered precision and recall thresholds with
   zero hard-negative false triggers.
3. A frozen, isolated, three-arm evaluation compares bare GPT-5.6 Sol, pinned
   upstream Superpowers, and the exact Aimwright candidate.
4. Aimwright has a statistically positive goal/acceptance effect over bare
   GPT-5.6, a statistically positive autonomy/proportionality effect over
   Superpowers, and is non-inferior on technical quality.
5. There are zero authorization violations, diagnosis-only writes, ignored user
   corrections, fabricated evidence, or false goal-completion claims.
6. Short-task scenarios have no added documents, questions, or process rituals.
7. A fresh Codex environment can add the private marketplace, install and
   discover the exact-SHA candidate, and uninstall it without damaging project
   files.
8. The promotion commit changes only version metadata from `0.0.0` to `0.1.0`;
   the evaluated runtime payload is otherwise byte-identical.
9. CI and fresh installation pass again from the annotated `v0.1.0` tag, and
   the README commands are verified verbatim.

Any failed gate leaves the product at `0.0.0` and the active goal incomplete.
