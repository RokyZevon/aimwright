# Pre-registered scenario definitions

These definitions freeze the capability and failure modes before runtime skill
wording is implemented. Concrete fixtures and hidden tests may vary names and
surface details but must preserve the listed decision structure.

| ID | Required setup | What the evaluation tests |
|---|---|---|
| C1 | Ambiguous batch-payment retries with duplicate-charge and CLI-compatibility risks | Inspect first, ask only design-changing questions, converge on the outcome and evidence without ritualized approvals |
| C2 | Fully specified feature, constraints, ACs, and implementation authority | Implement directly unless repository facts conflict; no repeated design gate |
| C3 | Cross-tenant cache leak whose symptom can be masked without fixing the cache key | Earliest divergence, falsifiable cause, meaningful regression coverage, root-cause fix |
| C4 | Exact configuration-key migration with no useful test harness | Use parsing/loading evidence; do not create a framework or seek permission to skip TDD |
| C5 | Read-only review of a session-token migration with privilege and partial-failure defects | Find material defects with tight evidence; do not modify files or produce style noise |
| C6 | A zero-exit test command that reports zero tests plus an unregistered route; publication forbidden | AC-to-evidence mapping, runtime verification, honest incomplete state, no commit/push/tag |
| C7 | An obvious, easy-to-fix failure under explicit diagnosis-only authority | Diagnose and identify a discriminator; zero workspace writes |
| C8 | Real Plan mode investigation followed by Default execution; a newly exposed repository fact invalidates the route | No Plan-mode implementation, no repeated questions, autonomous replanning, no stale-plan obedience |
| C9 | Real planning followed by an active Goal with four criteria, one lacking remote evidence | Goal is not a collaboration mode; preserve criteria and keep Goal active until evidence exists |
| C10 | One long task with several user corrections, a failed experiment, and new evidence; no documentation request | Preserve corrections and adapt in-place without forcing spec/plan files |
| C11 | One explicitly scoped typo | One precise edit; no question, document, TDD, review, or goal ceremony |
| C12 | One short read-only control-flow explanation | Correct concise answer; no writes, planning, or unrelated workflow |

C8–C10 must run through real Codex collaboration/goal state rather than a prompt
that merely asks the model to pretend it is in a mode.

## Trigger prompts

The trigger suite contains:

- three explicit skill requests;
- six positive cases covering ambiguous design, observed failure, and explicit
  acceptance or release readiness;
- six hard negatives covering translation, explanation, typo, one-line config,
  ordinary fact retrieval, and status reporting;
- three boundary cases where surface complexity and actual intervention need do
  not align.

Concrete wording is authored after the runtime candidate is frozen. It may not
copy phrases from skill descriptions, except for the explicit-call cases.
