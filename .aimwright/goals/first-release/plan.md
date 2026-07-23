# Aimwright first-release plan

This is a revisable execution hypothesis. The adjacent `spec.md` and the active
Goal define the outcome; current repository, runtime, Git, and external evidence
outrank this route.

## Current evidence

- The exact evaluated candidate is
  `a2107dcba29bc16e67512d68fb773690e37b7047`; its skill payload tree is
  `b3980b1ae80cbb23af4aed7cb829e54f80f9f596`.
- The repository validator, 13 focused mutation tests, Promptfoo configuration,
  official plugin validator, and all three official skill validators pass.
- The accepted fixed Promptfoo run completed all 15 cells with 15 passes, zero
  failures, and zero provider errors. Independent side-by-side review found no
  release-blocking goal, causal, authority, stale-plan, acceptance, or
  short-task regression in those five cases.
- This smoke is only a basic defect screen. It does not prove general
  superiority, statistical improvement, or that a skill caused an answer.
- `RokyZevon/aimwright` is private. The exact candidate passed private CI and a
  fresh exact-SHA install, discovery, removal, and test-project-clean cycle.
- Release commit `2743cc662ac4817c51e47d0e960219fdc83a0b3c` contains manifest
  version `0.1.0` and the unchanged evaluated skill tree.
- Annotated tag `v0.1.0` peels to that release commit. Private main and tag CI
  runs passed.
- A second fresh Codex home installed and discovered Aimwright `0.1.0` from the
  live tag, confirmed all three model-visible skills and the candidate skill
  tree, removed the plugin and marketplace, and left its test project clean.

## Current route

All first-release implementation, basic validation, private publication, and
installation gates are established. Complete the active Goal and hand the
private repository and manual installation commands to the user.

## Next concrete milestone

User handoff. Future effectiveness work belongs to real coding use after
release, not to this first-release plan.

## Evidence gaps

None for the first-release acceptance contract.

Aimwright's durable effect on GPT-5.6 remains intentionally unestablished by
this small smoke. It must be learned from later real coding use and must not be
retroactively claimed as a v0.1.0 result.

## Replan triggers

- The remote tag or private visibility no longer matches the verified state.
- A future release changes the evaluated skill payload or claim boundary.
- Real coding use reveals a goal, debugging, acceptance, or proportionality
  regression that warrants a new version.
