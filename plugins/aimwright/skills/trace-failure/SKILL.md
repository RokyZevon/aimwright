---
name: trace-failure
description: Diagnose a non-obvious observed bug, failing test or build, regression, performance problem, or unexpected runtime behavior by establishing evidence, locating the earliest divergence, and testing falsifiable hypotheses. Use when causality is uncertain, intermittent, cross-boundary, or disputed; a prior fix failed; or a discriminating reproducer or hypothesis is needed. Do not use for feature design, speculative review, routine implementation, or an obvious local failure whose cause is already directly established.
---

# Trace Failure

## Preserve the authority boundary

Distinguish a request to diagnose from authority to fix. For diagnosis-only or
review-only work, do not edit files, generate tracked fixtures, or run commands
whose workspace writes exceed that boundary. Report the cause, evidence,
uncertainty, and next useful discriminator.

Surface a decision before a fix only when it would change the user's outcome,
constraints, or authorization; require destructive or external action; or
materially expand scope or risk. Continue through design choices inside an
already authorized causal fix.

## Build a causal account

Start from the concrete failure and current state:

- establish expected versus observed behavior;
- inspect relevant logs, inputs, code paths, state, and recent changes;
- trace backward to the earliest meaningful divergence from correct behavior;
- separate observations from inferences;
- reproduce the failure or obtain a reliable discriminator when proportionate.

Form one falsifiable hypothesis when evidence points clearly, or a small
competing set when it does not. Choose the check that best distinguishes the
plausible causes. Treat that discriminator as a hypothesis too: an expected
result computed through the suspect path, or a check that a realistic relevant
defect would pass, cannot establish the cause or fix. Update or discard
hypotheses when evidence contradicts them; avoid exhaustive speculation and
stacked patches.

Do not force a long investigation when direct evidence already identifies a
local cause. Repeated failed fixes are evidence that the causal model, boundary,
or discriminator may be wrong; reopen them instead of escalating patch size.

## Fix and protect when authorized

Choose the change scope that fully addresses the supported cause and material
recurrence risk without unrelated work. Do not prefer a local patch when
evidence shows the surrounding boundary is wrong. Prefer a regression test or
stable reproducer when it provides useful proof. A pre-fix red is evidence only
when its output shows the intended failure path; even then it does not prove an
independent oracle or every claimed behavior. Test-first order is not a
universal gate; do not delete valid implementation merely because a test was
written later.

Validate the original failure, the causal boundary, and material adjacent risk.
Report what is established and untested. A check that never exercised the
failure path is not proof of a fix.
