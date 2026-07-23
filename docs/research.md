# Research basis

Research snapshot: 2026-07-23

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
evaluation on the actual workload. In one internal coding-agent sample, OpenAI
reports that leaner system prompts increased evaluation scores by roughly
10–15%, reduced total tokens by 41–66%, and reduced cost by 33–67%. OpenAI
describes those ranges as directional and says to validate them on the
application's own representative tasks; Aimwright does not treat them as a
promised gain.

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
- [Superpowers v6.1.1 release](https://github.com/obra/superpowers/releases/tag/v6.1.1)
- [Superpowers v6.1.0 release](https://github.com/obra/superpowers/releases/tag/v6.1.0)

## What Superpowers gets right

The comparison baseline is obra/superpowers v6.1.1, commit
`d884ae04edebef577e82ff7c4e143debd0bbec99`.

That is the current upstream release at this snapshot, not an older straw man.
Superpowers 6.1.0 itself compressed its always-loaded bootstrap, removed verbose
tool mappings that restated behavior modern agents already know, and removed
the Codex session-start hook because Codex has native skill discovery and the
bootstrap hook worsened the experience. Version 6.1.1 then fixed Codex
packaging so the removed hook could not be rediscovered accidentally. Those
changes move in the same direction as Aimwright, while the remaining
`using-superpowers` and workflow skills still impose a much broader mandatory
methodology than this project intends.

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

### Skill-by-skill disposition

The pinned Superpowers corpus contains 14 `SKILL.md` files and about 18,500
words. That is a source-size comparison, not a claim that every word is injected
on every turn. Aimwright's three runtime skills contain about 1,700 words in
total. The design decision is not “shorter is automatically better”; it is to
retain only interventions whose expected value exceeds the routing and
instruction cost for GPT-5.6.

| Superpowers area | Valuable intent retained | Mechanism not carried forward |
|---|---|---|
| `using-superpowers` | Make useful techniques discoverable | Skill checks before every response, the 1% trigger rule, and mandatory process-skill precedence |
| `brainstorming` | Inspect context, uncover the real outcome, challenge means, and define success | A hard gate for every creative change, fixed option counts, approval after every section, mandatory spec/commit, and a forced next skill |
| `writing-plans` + `executing-plans` | Structure genuinely complex work and review the route critically | Two-to-five-minute microsteps, universal TDD/commits, exact plan obedience, and a required worktree/review/finish chain |
| `using-git-worktrees` + `finishing-a-development-branch` | Isolate concurrent work and distinguish local, branch, PR, tag, and release states | Worktree ceremony before normal execution, exact completion menus, and workflow actions unrelated to the user's requested outcome |
| `test-driven-development` | Use red/green evidence when it proves the oracle and protects behavior | An exception-by-permission “iron law,” deleting valid code written before a test, and treating test order as correctness |
| `systematic-debugging` | Reproduce, trace the earliest divergence, and test falsifiable causes | A compulsory phase structure after the cause is already established or when another discriminator is stronger |
| parallel/subagent development | Delegate independent bounded work when it improves speed or quality | Fresh implementer plus multiple reviewer agents after every task regardless of coupling, risk, or available context |
| requesting/receiving review | Verify technically material criticism instead of accepting it performatively | Mandatory review cadence and language policing as process compliance |
| verification before completion | Require fresh evidence before a completion claim | Reducing acceptance to a command run “in this message”; Aimwright instead verifies the user's outer outcome and exact delivered state |
| `writing-skills` | Evaluate reusable agent guidance against behavior | Shipping plugin-authoring methodology as part of the end-user runtime workflow |

These are hypothesized GPT-5.6 failure risks, not measured verdicts on
Superpowers. A mechanism can be valuable for another model, team, or risk
profile. Aimwright's release evaluation therefore includes both bare GPT-5.6
and pinned Superpowers rather than assuming the architectural critique proves
superiority.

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
- no basic bare GPT-5.6 / Superpowers / candidate comparison at all;
- using successful installation or push as proof of product effectiveness.

## Aimwright design response

Aimwright uses three narrow skills instead of a global workflow:

- `shape-goal`: the design-correction front end and Plan bridge;
- `trace-failure`: extra causal discipline only after an observed failure;
- `prove-outcome`: the goal-level acceptance back end.

The implementation middle remains open to GPT-5.6. TDD, review, subagents,
persistent documents, and release operations are tools chosen according to the
task, not mandatory stages.

This architecture remains a hypothesis after the prerelease smoke. Prompt
length, validator success, installation, and subjective elegance are not
accepted proxies for durable model improvement. The useful signal must
eventually come from real coding work and concrete regressions that can improve
or remove instructions.

## Evaluation choice

OpenAI's current migration guidance recommends Promptfoo as the local,
code-managed replacement for the retiring Evals platform. Promptfoo provides a
built-in `openai:codex-sdk` provider that can run an explicit Codex model,
sandbox, working directory, and isolated `CODEX_HOME`, and can record heuristic
skill-read evidence. Aimwright therefore uses that provider directly rather
than maintaining a custom runner, grader, trace format, or statistical system.

The v0.1.0 gate runs five cases once against bare GPT-5.6 Sol, pinned
Superpowers, and the exact Aimwright candidate. The matched outputs are
inspected only for obvious defects in goal fidelity, causal reasoning,
acceptance honesty, stale-plan adaptation, and short-task proportionality.
Promptfoo also checks the three positive skill routes and the clear-task
negative boundary.

Sources:

- [OpenAI: moving from OpenAI Evals to Promptfoo](https://developers.openai.com/cookbook/examples/evaluation/moving-from-openai-evals-to-promptfoo)
- [OpenAI Codex use case: AI application evals with Promptfoo](https://learn.chatgpt.com/use-cases/ai-app-evals)
- [Promptfoo OpenAI Codex SDK provider](https://www.promptfoo.dev/docs/providers/openai-codex-sdk/)
- [Promptfoo: testing agent skills](https://www.promptfoo.dev/docs/guides/test-agent-skills/)

## What a passing evaluation can and cannot establish

Passing can establish that the exact candidate loaded the intended skills and
showed no release-blocking defect in this small, pinned smoke. It cannot prove
that Aimwright beats either baseline, improves every repository or workload, or
will remain useful on a future model or Codex build.

The release claim must stay at that scope. Broader confidence should come from
actual user work and a gradually accumulated regression set. A real task where
Aimwright causes ceremony, stale-plan obedience, weak technical judgment, or
false confidence is stronger evidence than a favorable interpretation of this
small prerelease sample.
