# Research basis

Research snapshot: 2026-07-22

Aimwright is based on a specific hypothesis: GPT-5.6 benefits from focused help
at goal formation, failure investigation, and outcome acceptance, but broad
workflow control can duplicate or suppress capabilities the model already has.
This document records the basis for that hypothesis; it is not effectiveness
evidence.

## Current OpenAI guidance

The current GPT-5.6 guidance emphasizes intent understanding: give the model the
underlying outcome, domain context, hard constraints, approval boundaries, and
success criteria rather than prescribing every step. It also recommends lean
prompts, one authoritative autonomy policy, simplified tools, and representative
evaluation on the actual workload. OpenAI reports directional gains from
leaning prompts in an internal coding-agent setup, while explicitly cautioning
that results vary.

Codex documents Plan and Default as collaboration modes and Goal as a separate
task-level objective and completion lifecycle. For unclear long work, official
guidance recommends using Plan to investigate and refine a measurable goal,
then setting Goal for persistent autonomous execution. A goal should express
Outcome, Constraints, and Verification.

Sources:

- [GPT-5.6 model guidance](https://developers.openai.com/api/docs/guides/model-guidance?model=gpt-5.6)
- [Codex long-running work](https://learn.chatgpt.com/docs/long-running-work)
- [Codex best practices](https://learn.chatgpt.com/guides/best-practices)
- [Codex developer commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli)
- [Codex skills](https://learn.chatgpt.com/docs/build-skills)
- [ExecPlans cookbook](https://developers.openai.com/cookbook/articles/codex_exec_plans)

## What Superpowers gets right

The comparison baseline is obra/superpowers v6.1.1, commit
`d884ae04edebef577e82ff7c4e143debd0bbec99`.

Valuable intent to preserve:

- use design work to prevent implementing the wrong outcome;
- challenge assumptions and compare real alternatives;
- investigate causes rather than stacking symptom patches;
- use tests as behavioral and causal evidence;
- review material risks rather than equating code production with quality;
- require fresh evidence before completion claims;
- use structure for genuinely complex work.

Mechanics not adopted by Aimwright:

- unconditional or near-unconditional bootstrap triggering;
- a fixed brainstorming → plan → worktree → TDD → execution → review → finish
  chain;
- fixed question counts, option counts, section approvals, micro-step size, or
  commit cadence;
- plan obedience after repository evidence invalidates the plan;
- universal TDD or reviewer/subagent gates;
- automatic worktrees, commits, pushes, or branch-finishing menus;
- moralized process language or treating methodology compliance as correctness.

## Lessons from the former Superpowers Lite prototype

Useful ideas retained:

- adaptive execution depth;
- material-question filtering;
- evidence-led debugging and earliest-divergence analysis;
- diagnosis/fix authorization separation;
- risk-proportionate review and testing;
- claim-to-evidence verification and exact delivery-state reporting;
- no automatic hooks, worktrees, commits, or pushes;
- official structural validation, isolated installation, mutation checks, and
  pinned research sources.

Failures that Aimwright must not repeat:

- architecture fixed in advance around four broad workflow skills;
- no real goal-shaping replacement for Superpowers brainstorming;
- verification scoped to the code change rather than the user's outer outcome;
- declaring `v0.1.0` after structure checks, one fixture, and narrative scenario
  review while the repository's own research still called net benefit a
  hypothesis;
- no controlled bare GPT-5.6 / Superpowers / candidate comparison;
- evaluators exposed to the intended skill behavior and expected answers;
- using successful installation or push as proof of product effectiveness.

## Aimwright design response

Aimwright uses three narrow skills instead of a global workflow:

- `shape-goal`: the design-correction front end and Plan bridge;
- `trace-failure`: extra causal discipline only after an observed failure;
- `prove-outcome`: the goal-level acceptance back end.

The implementation middle remains open to GPT-5.6. TDD, review, subagents,
persistent documents, and release operations are tools chosen according to the
task, not mandatory stages.

This architecture remains a hypothesis until the frozen three-arm evaluation
passes. Prompt length, validator success, and subjective elegance are not
accepted proxies for model improvement.
