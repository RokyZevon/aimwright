---
name: shape-goal
description: Refine software work into the right outcome, constraints, acceptance evidence, and a revisable route. Use in Plan or Default when a material product or architecture choice is unresolved, a proposed mechanism may be standing in for the outcome, or substantial work spans several deliverables or evidence layers and could be mistaken for a local green check. For a clear substantial request, skip generic brainstorming and decide whether a native Codex Goal would protect completion. Do not use to gate routine edits, single-check tasks, diagnosis-only requests, or every creative change.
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

Judge outcome shaping and Goal protection independently. A clear outcome can
still benefit from a Goal when its completion spans several deliverables or
evidence layers and a local success could be mistaken for the whole result.
Duration, file count, or an imagined number of steps is not enough by itself;
keep a task with one direct result and one direct check free of Goal ceremony.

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

When Goal protection applies, adapt the handoff to the current Goal state,
authorization, and host capability:

- Reuse a matching active Goal. Before changing Goal state, establish the
  current Goal with the host capability when available; if its state cannot be
  established, keep the proposal conditional.
- Limit a proposed Goal to the stable `Outcome`, `Constraints`, and
  `Verification`; keep implementation steps, milestones, tools, TDD,
  delegation, and reviewer roles out of it.
- An explicit request to create, set, or start a Goal authorizes creation.
  Otherwise show the exact draft and ask once before changing Goal state. If
  creation is unsupported, provide exact `/goal` text.

For mode transitions, conflicting Goals, execution adaptation, or durable
documents, read [the Plan and Goal bridge](references/plan-goal-bridge.md).
Give only the state recommendation relevant to the current request.

For short or same-task work, keep the contract in the conversation.
Aimwright-owned durable goal documents belong under
`<relevant-repo-root>/.aimwright/goals/<goal-slug>/`; the bridge defines when
they are useful, the `spec.md` and `plan.md` responsibilities, and the required
write authorization.
