---
name: trace-failure
description: Diagnose a non-obvious observed bug, failing test or build, regression, performance problem, or unexpected runtime behavior by establishing evidence, locating the earliest divergence, and testing falsifiable hypotheses. Use when causality is uncertain, intermittent, cross-boundary, or disputed; a prior fix failed; or a discriminating reproducer or hypothesis is needed. Do not use for feature design, speculative review, routine implementation, or an obvious local failure whose cause is already directly established.
---

# Trace Failure

Find the cause of an observed failure without turning debugging into a fixed
ritual. Let the strength of existing evidence determine how much investigation
is needed.

## Preserve the authority boundary

Distinguish a request to diagnose from authority to fix. For diagnosis-only or
review-only work, do not edit files, generate tracked fixtures, or run commands
whose workspace writes would violate the boundary. Report the cause, evidence,
remaining uncertainty, and the next useful discriminator.

Surface a decision before a fix only when it would change the user's outcome,
constraints, or authorization; require destructive or external action; or
materially expand scope or risk beyond the request. Design judgment inside an
already authorized causal fix is not by itself a reason to stop.

## Build a causal account

Start from the concrete failure and current state:

- establish expected versus observed behavior;
- inspect relevant logs, inputs, code paths, state, and recent changes;
- reproduce the failure or obtain a reliable discriminator when proportionate;
- trace backward to the earliest meaningful divergence from correct behavior;
- separate observations from inferences.

Form one falsifiable hypothesis when evidence points clearly, or a small
competing set when it does not. Choose the check that best distinguishes the
plausible causes. Update or discard them when evidence contradicts them. Avoid
exhaustive speculation and stacked patches.

Do not force a long investigation when direct evidence already identifies a
local cause, such as an unambiguous syntax or wiring error. Conversely, repeated
failed fixes are evidence that the causal model or assumed boundary is wrong;
reinspect them instead of escalating patch size by habit.

## Fix and protect when authorized

Choose the change scope that fully addresses the supported cause and material
recurrence risk while avoiding unrelated work. Do not prefer a local patch when
evidence shows that the surrounding boundary or abstraction is wrong. Prefer a
regression test or stable reproducer when it provides useful proof that the
failure was real and the fix addresses it. When observing the pre-fix failure
would establish that the oracle is meaningful, do so; do not treat test-first
order as a universal requirement or delete valid implementation merely because
a test was written later.

Validate the original failure, the causal boundary, and material adjacent risk.
Report what the evidence establishes and what remains untested. A passing check
that never exercised the failure path is not proof of a fix.
