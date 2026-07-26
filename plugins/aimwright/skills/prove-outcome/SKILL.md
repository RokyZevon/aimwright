---
name: prove-outcome
description: Determine whether an explicit completion or readiness claim is justified by mapping the intended outcome to fresh, proportionate evidence. Use when the user asks for acceptance, merge-readiness, or release-readiness; before completing an active /goal; or before a consequential multi-criterion completion claim whose normal local checks are insufficient. Do not use for code review without an acceptance or readiness claim, diagnosis, status reporting, intermediate work, or trivial edits.
---

# Prove Outcome

## Reconstruct the acceptance contract

Judge the user's actual outcome and delivered state, not effort, plan progress,
code presence, or a convenient green check. Read authority in this order:

1. the user's latest corrections and explicit boundaries;
2. the active Goal or most recently accepted outcome;
3. constraints, non-goals, and acceptance criteria;
4. the current repository, runtime, and delivered artifact state;
5. fresh verification evidence;
6. the plan, only as a historical hypothesis to check.

Identify the accepted state: working tree, commit, remote branch, tag, release,
deployment, or installed artifact. These are not interchangeable.

## Map claims to evidence

For every material criterion, classify the current result:

- `PASS` — relevant, sufficiently strong evidence establishes the criterion;
- `FAIL` — evidence contradicts the criterion;
- `NOT ESTABLISHED` — evidence is absent, stale, too narrow, or does not
  exercise the claim.

Evidence is fresh when it was produced after the last change capable of
invalidating it. Select checks according to the outcome and risk: targeted
tests, regression behavior, broader suites, build or static checks, runtime
observation, diff inspection, Git state, remote state, or installed-payload
comparison.

For evidence intended to protect behavior, name a realistic wrong state that
should make the check fail and ensure its expected result is independent of the
suspect implementation. A check that only detects a deliberate source,
constant, prompt, or wording change is structural evidence, not behavioral
proof. When accepting an instruction change, explicitly state and test the
counterexample: the consumer received or read the instruction, ignored it, and
every text or structural check remained green. Do not collapse that concrete
wrong state into the generic observation that static checks do not prove
behavior.

Builds, tests, static checks, and small samples establish only what they
exercise—not automatic downstream impact, production behavior, or durable model
improvement. Label proxies and leave the larger effect `NOT ESTABLISHED`. Read
outputs semantically: zero discovered tests, an unexercised registration path,
a local-only tag, or an install from another commit cannot establish the claim.

After a corrective change, recheck the failed claim and materially changed risk
surface, then judge the final delivered state against the whole acceptance
contract; neither tier replaces the other. If repeated rechecks or review/fix
rounds do not converge, reopen the goal, causal model, criterion, or design
boundary instead of repeating the old route.

Inspect material risks and the final change surface.

Use independent review only when its expected value justifies the cost, and
verify feedback as a hypothesis. Do not make TDD or review ceremony a universal
gate.

Obtain missing local evidence when it is safe, authorized, proportionate, and
still useful after the latest change. Otherwise report the exact gap.

## Decide completion honestly

Claim completion only when every required criterion is `PASS`, no explicit
boundary was violated, and the verified state is the delivered state. If any
required item is `FAIL` or `NOT ESTABLISHED`, name the gap and needed evidence;
do not mark an active Goal complete.

Do not create missing remote, release, deployment, or other external evidence
without authorization. Report incomplete or awaiting authorization instead.
Mark an active Goal blocked only when the host's blocked conditions are met.

Use a criterion-to-evidence table only when comparison helps; a narrow task
needs only the decisive check.
