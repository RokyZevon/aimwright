# Aimwright first-release plan

This is a revisable execution hypothesis. The adjacent `spec.md` is the product
and acceptance contract.

## Current evidence

- GPT-5.6 guidance favors intent understanding, outcome-focused prompts, compact
  autonomy boundaries, and representative workload evaluation over duplicated
  process instructions.
- Codex exposes Plan and Default as collaboration modes. Goal is a separate
  lifecycle attached to the task and supplies completion criteria.
- Upstream Superpowers v6.1.1 preserves valuable design, debugging, testing,
  review, and verification intent but connects them through broad triggers and
  mandatory mechanics.
- The former Superpowers Lite prototype had useful lightweight debugging and
  evidence rules, but its research explicitly called effectiveness a
  hypothesis. Structural validation and a handful of forward tests did not
  justify its `v0.1.0` completion claim.
- The Aimwright repository is new, private remote creation is intentionally
  deferred, and all candidate metadata remains `0.0.0`.

## Current route

1. Freeze this product contract, the three-skill boundary, evaluation scenarios,
   scoring rubric, hard failures, and promotion rules before runtime wording.
2. Implement the smallest viable plugin payload:
   `shape-goal`, `trace-failure`, and `prove-outcome`.
3. Add repository validation, negative mutations, CI, and manual-install docs.
4. Run isolated structural and routing tests. Fix runtime wording only before
   the final candidate freeze.
5. Run fail-fast three-arm development scenarios. If a hard failure exposes a
   design defect, revise the candidate and invalidate prior behavior evidence.
6. Freeze an exact candidate SHA and a separate holdout bundle. Run the complete
   matched three-arm evaluation and blind scoring.
7. If and only if every behavioral threshold passes, create a private GitHub
   repository, push the exact candidate, verify exact-SHA CI and fresh install,
   and perform uninstall checks.
8. Create a promotion-only commit, rerun structural/install/trigger smoke,
   annotate `v0.1.0`, push it, and verify installation from the tag.

## Next concrete milestone

Create the pre-registered evaluation protocol and then initialize the three
skills with the official skill scaffold. No runtime skill body should be written
before the protocol is present in Git history.

## Evidence gaps

- Runtime skill wording has not been forward-tested.
- Trigger precision and recall are unknown.
- No controlled comparison currently establishes net benefit over bare GPT-5.6
  or upstream Superpowers.
- Fresh private-source installation and tag installation have not occurred.

## Replan triggers

- Native Codex skill routing cannot reliably distinguish the three triggers.
- The Plan/Default/Goal behavior differs from the inspected Codex version.
- A development evaluation reveals broad-trigger overhead or a false completion.
- Official validators or install semantics require a packaging change.
- The full evaluation fails any hard gate or primary endpoint.

When a trigger fires, preserve the outcome and acceptance criteria, revise this
route, and keep the release version at `0.0.0`.
