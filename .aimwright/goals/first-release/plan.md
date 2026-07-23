# Aimwright first-release plan

This is a revisable execution hypothesis. The adjacent `spec.md` and the active
Goal define the outcome; current repository, runtime, Git, and external evidence
outrank this route.

## Current evidence

- The active Goal was replaced on 2026-07-23 with the lightweight release
  contract. The earlier research-grade effectiveness protocol is no longer
  authoritative.
- OpenAI's current eval migration guidance recommends Promptfoo, and Promptfoo
  now provides built-in Codex providers. A custom Codex eval platform is not
  justified for this release.
- The real product effect cannot be established by a small prerelease suite.
  The first-release smoke only needs to expose obvious prompt, safety,
  proportionality, and installation defects.
- Aimwright currently contains three independent runtime skills:
  `shape-goal`, `trace-failure`, and `prove-outcome`.
- A runtime audit found no mandatory lifecycle, TDD, reviewer, subagent,
  worktree, commit, publication, or durable-document chain. A few local wording
  changes were identified to avoid local-patch bias, strengthen acceptance
  criteria, and distinguish proxy evidence from real effects.
- The manifest remains `0.0.0`. No GitHub remote, release tag, or private
  installation evidence exists.
- The superseded custom evaluation machinery has been removed. The replacement
  contains only Promptfoo configuration, exact dependency locks, instructions,
  and a privacy-safe result summary.
- The repository validator and 13 focused mutation tests pass. The current
  plugin passes the official plugin validator, all three skills pass the
  official skill validator, and Promptfoo accepts the configuration.

## Current route

1. Align the runtime wording, README, and this durable contract with the active
   Goal.
2. Remove the custom matrix runner, freeze/evidence pipeline, schemas,
   grader/blinding machinery, and their tests.
3. Add a pinned, minimal Promptfoo configuration using its built-in Codex
   provider and five fixed three-arm smoke cases. Keep only the smallest setup
   needed to isolate Codex homes and plugin payloads.
4. Run repository checks, official plugin and skill validators, focused
   mutation tests, and the trigger-boundary smoke.
5. Run the 15 Promptfoo executions once and inspect the hard gates and obvious
   regressions. Fix product defects and rerun only after the candidate changes;
   do not manufacture a superiority claim.
6. If every local gate passes, commit the exact `0.0.0` candidate, create the
   private GitHub repository, push it, verify CI, and perform a fresh exact-SHA
   install/discovery/uninstall cycle.
7. Only then promote the manifest to `0.1.0` without changing evaluated skill
   payloads, push private `main`, create annotated `v0.1.0`, verify its pointer
   and CI, and repeat the fresh tag-based install cycle.
8. Complete the active Goal only after every requirement in `spec.md` has
   current authoritative evidence.

## Next concrete milestone

Finish the independent diff review, commit a clean `0.0.0` candidate, construct
the three isolated Codex homes from that commit, and run the 15 Promptfoo cells
once.

## Evidence gaps

- No clean candidate commit records the reviewed Promptfoo configuration and
  pinned dependency versions yet.
- No five-case three-arm smoke has run.
- Trigger discovery, hard-gate behavior, and short-task proportionality are
  unverified.
- No private GitHub repository, remote CI result, exact-SHA installation,
  release tag, or tag-based installation exists.

## Replan triggers

- Promptfoo's built-in Codex provider cannot load the three isolated skill
  payloads with the current authenticated Codex runtime.
- A smoke case exposes a runtime prompt defect or an ambiguous assertion.
- A structural validator reveals an unsupported package field or layout.
- Private exact-SHA installation behaves differently from local discovery.
- Any runtime payload changes after the smoke candidate is recorded.
