---
name: shape-goal
description: Refine software work with material outcome or design ambiguity into the right outcome, constraints, acceptance criteria, and a revisable milestone plan. Use for brainstorming, scoping, or planning when the outcome or a material product or architecture choice is unresolved; when a substantial proposed mechanism may be standing in for an unstated outcome or unproven success condition; or when Plan mode must turn a fuzzy request into a measurable goal. Do not use to gate already clear work or routine edits, diagnosis-only requests, or every creative change.
---

# Shape Goal

Separate the relatively stable goal contract from the provisional execution
hypothesis. Prevent implementation from becoming efficient progress toward the
wrong outcome without taking execution judgment away from Codex.

## Ground the decision

Inspect the actual repository, artifacts, current behavior, and prior user
corrections that can change the design. Do not begin with a generic interview or
ask the user for facts that are cheaply discoverable.

Identify:

- the user-visible outcome and who needs it;
- whether the requested mechanism is a requirement or only a proposed means;
- hard constraints, non-goals, compatibility needs, and approval boundaries;
- material unknowns and assumptions;
- acceptance criteria and the evidence that could establish each one.

Ask the fewest questions needed about unresolved choices whose answers can
materially change the outcome, architecture, risk, or authorization. Ask
sequentially when one answer determines the next question; otherwise group
closely related decisions. Compare alternatives only when real tradeoffs exist;
do not manufacture a fixed number of options or approval sections.

If the request is already sufficiently specified, say so and move directly to a
proportionate route. Do not use brainstorming as a gate.

## Form the two contracts

Keep these concepts distinct:

**Outcome contract — relatively stable**

- outcome;
- constraints and approval boundaries;
- non-goals;
- acceptance criteria and required evidence;
- user corrections that changed one of those contract elements.

Try to construct one plausible state in which every listed criterion passes but
the user's real outcome still fails or a hard boundary is violated. If such a
state exists, repair the material gap; do not expand this into an exhaustive
checklist.

**Execution hypothesis — revisable**

- confirmed facts and important assumptions;
- a few outcome-oriented milestones;
- the next concrete milestone;
- risks, evidence gaps, and replan triggers;
- the likely validation route;
- rejected routes, failed experiments, and corrections that changed only the
  route.

Only detail the route as far as current evidence supports. Preserve the outcome
contract while it remains sound, but propose a contract revision when new
evidence shows that the outcome, constraints, or acceptance criteria are
infeasible, contradictory, or insufficient. Revise the execution hypothesis
autonomously whenever repository reality, new evidence, or a later user
correction invalidates only the route. Completing the old plan is not
completion of the goal.

Do not prescribe TDD, reviewers, subagents, worktrees, commits, or exact
micro-steps unless the task-specific risk or repository convention makes them
useful.

## Respect Codex state

A planning-only request does not authorize implementation. A skill can
recommend a collaboration-mode transition but cannot claim to have switched
Plan or Default mode.

When planning must decide whether to remain in Plan, enter Default, set or
revise a Goal, or create durable documents, read
[the Plan and Goal bridge](references/plan-goal-bridge.md). Give the one relevant
state recommendation rather than a lifecycle menu.

For short or same-task work, keep the contract in the conversation. The bridge
defines when durable documents are useful, where they belong, and what
authorization is required; do not create them as ceremony.
