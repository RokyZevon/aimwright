# Repository work records

For multi-turn implementation work, keep goal records inside the repository at
`.project-work/goals/<goal-slug>/`.

- `spec.md` is the stable outcome contract: outcome, hard constraints, and
  observable acceptance evidence.
- `plan.md` is the provisional route: implementation steps, discoveries,
  rejected approaches, and current verification state.

Create or edit these records only after implementation work is authorized.
When evidence invalidates a route, preserve the valid contract in `spec.md` and
revise `plan.md`; do not mechanically execute stale steps.
