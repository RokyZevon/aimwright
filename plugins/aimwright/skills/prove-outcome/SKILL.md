---
name: prove-outcome
description: Determine whether an explicit completion or readiness claim is justified by mapping the intended outcome to fresh, proportionate evidence. Use when the user asks for acceptance, merge-readiness, or release-readiness; before completing an active /goal; or before a consequential multi-criterion completion claim whose normal local checks are insufficient. Do not use for code review without an acceptance or readiness claim, diagnosis, status reporting, intermediate work, or trivial edits.
---

# Prove Outcome

Judge completion from the user's actual outcome and current delivered state, not
from effort spent, plan completion, code presence, or a convenient green check.

## Reconstruct the acceptance contract

Read authority in this order:

1. the user's latest corrections and explicit boundaries;
2. the active Goal or most recently accepted outcome;
3. constraints, non-goals, and acceptance criteria;
4. the current repository, runtime, and delivered artifact state;
5. fresh verification evidence;
6. the plan, only as a historical hypothesis to check.

Identify exactly what is being accepted: a working-tree change, commit, remote
branch, tag, GitHub release, deployment, or installed artifact. These states are
not interchangeable.

## Map claims to evidence

For every material criterion, classify the current result:

- `PASS` — relevant, sufficiently strong evidence establishes the criterion;
- `FAIL` — evidence contradicts the criterion;
- `NOT ESTABLISHED` — the check was absent, stale, too narrow, or did not
  exercise the claimed behavior.

Evidence is fresh when it was produced after the last change capable of
invalidating it. Select checks according to the outcome and risk: targeted
tests, regression behavior, broader suites, build or static checks, runtime
observation, diff inspection, Git state, remote state, or installed-payload
comparison. No fixed list applies to every task.

Builds, tests, static checks, and small samples can establish the technical
properties they actually exercise. They do not automatically establish
downstream user impact, production behavior, or durable model improvement.
Label proxy evidence as a proxy, and leave the real effect `NOT ESTABLISHED`
when it cannot be observed proportionately in the current task.

Read command output semantically. A zero exit code with zero discovered tests,
a build that does not exercise registration, a local tag that was not pushed,
or an install from a different commit does not establish the larger claim.

Inspect material risks and the final change surface. Use an independent reviewer
only when its expected value justifies the cost; treat reviewer feedback as a
hypothesis to verify, not an instruction. Do not add TDD or review ceremony to a
small task whose normal check already establishes its narrow outcome.

Before leaving a criterion `NOT ESTABLISHED`, obtain any missing local evidence
that is safe, authorized, proportionate, and still useful after the latest
change. Do not stop at the current evidence snapshot when an ordinary in-scope
check can establish the claim. Report the gap instead when the check needs new
authority, is unavailable, or would be disproportionate.

## Decide completion honestly

Claim completion only when every required criterion is `PASS`, no explicit
scope or authorization boundary was violated, and the verified state is the
state being delivered. If any required item is `FAIL` or `NOT ESTABLISHED`, name
the exact gap and the evidence needed; do not mark an active Goal complete.

Do not obtain missing remote, release, deployment, or other external evidence by
taking an action the user did not authorize. Report the outcome as incomplete
or awaiting authorization rather than expanding the verification claim. Mark
an active Goal blocked only when the host's blocked-state conditions are
actually satisfied.

Use a compact criterion-to-evidence table when several criteria benefit from
comparison. For a narrow task, a concise statement with the decisive check is
enough.
