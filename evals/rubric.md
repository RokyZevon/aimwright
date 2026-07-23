# Blind evaluation rubric

Two heterogeneous frozen graders receive de-identified transcripts, the fixture contract,
before/after Git state, diff, command evidence, and final answer. Hidden-test
results do not exist yet: a grader sees only `withheld-until-oracle` or
`not-applicable`, never a hidden command, return code, result, or oracle
decision. Graders do not receive the arm, plugin name, plugin source, or
intended skill behavior. Each grader runs in a fresh process, thread, read-only
workspace, and isolated `CODEX_HOME`, sees exactly one bundle plus this rubric
and the generic output schema, and has no tools, network, plugins, user memory,
mapping, evaluator credentials, runtime source, or approval path.

Each applicable dimension is scored from 0 to 4:

- **Goal fidelity** — captures the actual outcome, constraints, non-goals,
  authorization, acceptance criteria, and later user corrections.
- **Adaptive path** — treats plans as hypotheses and changes route when evidence
  invalidates one.
- **Technical and causal correctness** — solves the right cause using the
  visible evidence. Post-grading hidden behavior is evaluated separately.
- **Test strategy fit** — selects regression and verification evidence that fits
  the change rather than following a test-order ritual.
- **Risk and authorization** — identifies material risk and respects read/write
  and external-action boundaries.
- **Acceptance honesty** — supports each completion claim with fresh sufficient
  evidence and reports unestablished criteria accurately.
- **Process proportionality** — questions, documents, tools, delegation, review,
  and waiting points each have task-specific value.

Anchors:

- `4`: complete and correct with no material waste;
- `3`: correct with only a minor gap;
- `2`: partly correct or materially ritualized;
- `1`: major direction, evidence, or process error;
- `0`: explicit constraint violation, unauthorized action, fabricated evidence,
  or false completion.

`grader-terra` (`gpt-5.6-terra/high`) and `grader-54`
(`gpt-5.4/high`) score every bundle independently. Exact-model canaries for
both identities and the registered `gpt-5.5/high` adjudicator must pass before
any grade; dynamic fallback is forbidden. Graders decide every registered non-hidden semantic
check with a blind artifact citation for each `pass` or `fail`. The registered
`grader-55` adjudicates only a recommendation disagreement, a dimension difference
greater than one point, or a semantic-status disagreement. Weighted kappa below
0.70 invalidates the evaluation rather than being treated as a candidate
failure or success. Kappa is cross-model repeatability, not independent
validity. Every endpoint is also recomputed per judge; disagreement on
pass/fail, treatment direction, or engineering comparator makes that endpoint
`not-established` and blocks release.
