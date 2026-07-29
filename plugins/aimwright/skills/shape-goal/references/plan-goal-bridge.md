# Plan, Default, and Goal bridge

Codex has two collaboration modes: Plan and Default. The product calls its
outer task lifecycle “Goal mode,” but a Goal is a completion contract that can
remain active across both collaboration modes; it is not a mutually exclusive
third collaboration mode.

## Recommend the next state

Do not require Plan before Goal-backed work. In Default, assess Goal protection
even when the outcome needs no shaping. When it applies and the outcome,
authorization, and required verification are sufficiently defined, form or
audit the Goal directly. When it does not apply, keep the outcome contract in
the conversation.

In Plan, resolve choices that could materially change the outcome,
architecture, risk, or authorization before any Goal handoff. Give the relevant
recommendation below rather than presenting all four as a lifecycle menu.

### Continue planning

Use when a user decision can still materially change the outcome, architecture,
risk, or authorization; a core feasibility assumption is untested; or an
acceptance criterion cannot yet be connected to observable evidence.

### Revise the active goal

Use when the current goal mistakes a mechanism for the outcome, conflicts with
a later user correction, omits a decisive boundary, or cannot determine real
completion. Stay in Plan and provide:

```text
Current objective:
Proposed objective:
Why the change is material:
Acceptance impact:
```

Do not falsely complete the old goal to replace it. If the environment cannot
edit the goal directly, provide the exact replacement objective and ask the
user to apply it through the Goal update mechanism that the current host
actually exposes.

### Ready for Default

Use when the outcome and scope are stable enough, material user choices are
resolved, acceptance evidence is defined, the first implementation milestone is
safe and authorized, and remaining unknowns can be handled during execution.

If an active Goal exists, state that it remains authoritative; otherwise
preserve the accepted outcome contract in the conversation. In either case,
state that the plan remains provisional. Recommend switching to Default; do not
claim that the switch has already happened. Once in Default, do not repeat the
interview or resolved approvals.

### Set a Goal when none is active

Use when Goal protection applies, no matching Goal is active, and the user
wants sustained autonomous completion. Provide a concise goal-ready text, no
more than 4,000 characters:

```text
Outcome:
Constraints:
Verification:
```

Apply the parent `SKILL.md` handoff rule, then recommend entering Default when
implementation is authorized.

## Adapt during execution

In Default, treat current repository state and fresh evidence as more
authoritative than the planned route.

- If the route fails but the goal and authorization remain unchanged, revise
  the route and continue autonomously.
- Return to Plan when a new user decision, goal change, architecture or material
  risk choice, or authorization boundary needs resolution.
- Change the active goal only when the outcome, constraints, or completion
  contract changed—not when implementation details changed.
- Never execute stale steps merely because they remain in a plan.

## Optional durable documents

Do not create plan files by default. Use them for genuinely long-lived,
cross-task, compaction-prone, high-risk, audit-sensitive, or explicitly
documented work.

In the Aimwright-owned directory named by the parent skill, `spec.md` holds the
stable goal contract, accepted user corrections, scope, authorization, and
acceptance evidence requirements. Put a correction in the spec only when it
changes that contract. `plan.md` holds current facts, assumptions, route,
rejected approaches, failed experiments, next milestone, evidence gaps, and
replan triggers. Revise the plan freely when evidence changes. Do not infer
goal completion from plan checkboxes.

A planning-only request does not itself authorize writing these files. Create
them only when the request or repository convention already authorizes
workspace writes; otherwise keep the contract in the conversation and propose
the exact paths.
