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
- `RokyZevon/aimwright` exists as a private repository. Remote `main` pointed to
  the exact candidate, and candidate CI run `30022443598` passed.
- A fresh Codex home checked out that exact SHA, discovered and installed
  Aimwright `0.0.0`, exposed all three skills to model prompt input, removed the
  plugin and marketplace, and left its isolated test project clean.
- The manifest is now promoted locally to `0.1.0`. The evaluated skill payload
  has not changed.

## Current route

1. Validate the promotion tree and prove that its skill payload is
   byte-identical to the evaluated candidate.
2. Commit the promotion, create annotated tag `v0.1.0`, and push private `main`
   and the tag.
3. Verify the remote branch and peeled tag commit, then require every Validate
   workflow for the release commit to pass.
4. From a second fresh Codex home, add the marketplace at live ref `v0.1.0`,
   install and discover Aimwright `0.1.0`, verify the pinned skill tree, remove
   it, and confirm the isolated test project remains clean.
5. Complete the active Goal only after every requirement in `spec.md` has fresh
   authoritative evidence.

## Next concrete milestone

Validate and publish the promotion commit without changing any file under
`plugins/aimwright/skills/`.

## Evidence gaps

- No promotion commit or annotated `v0.1.0` tag exists yet.
- Release-commit CI and the fresh tag-based installation cycle have not run.

## Replan triggers

- The promotion changes the candidate skill payload tree.
- A validator or release CI job fails.
- The remote tag does not peel to the intended release commit.
- Private tag installation behaves differently from exact-SHA installation.
- Any release artifact or document overstates the evidence from the basic
  smoke.
