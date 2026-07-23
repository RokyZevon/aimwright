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
- Aimwright now has three narrow runtime skills, an optional Plan/Default/Goal
  bridge, repository validation with negative mutations, and a local fresh-home
  installation smoke. A fresh 2026-07-23 run of the official plugin validator
  and all three official skill validators passed. The three runtime `SKILL.md`
  files total about 1,500 words including frontmatter; those structural facts
  are not effectiveness evidence.
- The matched core and trigger protocols are machine-readable. Real app-server
  development probes have confirmed that the pinned Codex build can drive Plan,
  Default, and Goal state, but those probes are not scored effectiveness evidence.
- The core and trigger matrix runner now seals a durable model-exposure marker
  before each turn and permits retry only for explicitly proven pre-exposure
  harness contamination. An interruption, malformed result, or failure after
  exposure consumes the cell and terminates the formal matrix.
- Blind identity derives from exact candidate and Superpowers Git blobs.
  Grading uses two heterogeneous independent judges, a third heterogeneous
  adjudicator only for registered disagreement, and per-dimension reliability
  gates. Hidden oracles remain unavailable until blind grading is complete.
- Formal grading now has a single canonical, globally serial one-shot runner
  for all 216 independent grades and every automatically derived adjudication.
  Prompt authoring is bound to a separate isolated one-shot execution ledger.
  Run-order randomization now has a module-canonical, internally generated
  256-bit CSPRNG ceremony with duplicate pre-randomization snapshots, durable
  pre-draw reservation, exact-context resume, and a post-draw drift check.
  Freeze, matrix, grader-canary, and release validators enforce the same
  ceremony binding.
- On 2026-07-23, after the last harness change and with no concurrent writes,
  the repository mutation suite passed `63/63`, the development-smoke suite
  passed `38/38`, and the complete formal-harness suite passed `309/309`.
  Development runners now fail closed on the pinned Codex version and
  executable SHA before every model start; semantic failures return nonzero.
  These results validate the harness mechanics, not plugin effectiveness.
- A fresh independent runtime review found no mandatory lifecycle, skill chain,
  TDD, reviewer, worktree, or publication ritual. It did identify and close four
  wording risks: planning no longer implies authority to write documents,
  contract corrections and route corrections have distinct homes, an
  authorized causal fix is not stopped merely for requiring design judgment,
  and acceptance actively obtains safe proportionate local evidence before
  declaring it unavailable. This is static risk reduction, not behavior proof.
- The repository is still local, private remote creation is intentionally
  deferred, and all candidate metadata remains `0.0.0`.

## Current route

1. Commit a clean `0.0.0` development candidate after the final static,
   official-validator, privacy, and repository-state scans.
2. Run fail-fast development comparisons on
   separate, non-scored prompts and fixtures covering Plan→Default replanning,
   an active Goal with incomplete evidence, causal debugging, acceptance,
   ordinary explanations, and short-task non-interference. Confirm model
   availability and the exact pinned Codex and Superpowers builds first. Do not
   expose or reuse a frozen matrix cell as a tuning smoke.
3. If a hard failure exposes a runtime defect, revise the candidate, rerun static
   review, and invalidate all earlier behavioral observations.
4. Commit a runtime lock. After that commit, independently seal the concrete
   scored prompt wording within the pre-registered scenario contracts and make
   no further runtime change. Give a fresh isolated author only the scenario
   contract, schemas, and mechanically sanitized case/event brief—never runtime
   skills or provisional prompt text. Verify mechanically that the direct-child
   prompt-seal commit replaces every prompt string and changes no other JSON
   pointer or byte.
5. Build the complete non-random freeze snapshot twice and require canonical
   equality. Only then durably reserve the module-canonical ceremony path and
   draw one internal 256-bit CSPRNG seed. Permit resume only for the exact
   mechanically derived candidate/runtime-lock/Superpowers/author-ledger/input
   context; treat a partial, corrupt, or mismatched ceremony as terminal. Require
   a third equal snapshot after the draw, then freeze the exact `0.0.0` candidate
   SHA, executable hash, fixture/oracle hashes, ceremony binding, and precomputed
   run order. The first model execution of every frozen cell must be its scored
   execution.
6. Run the complete matched three-arm core and two-arm trigger matrices. Seal
   pristine captures, create de-identified bundles and private mappings, obtain
   two independent blind grades through the canonical one-shot runner plus every
   and only preregistered adjudication, resolve the grading records, and only
   then derive hidden-oracle records and the frozen statistical analysis.
7. If and only if every behavioral threshold passes, create a private GitHub
   repository, push the exact candidate, verify CI and exact-SHA fresh install,
   and perform uninstall checks.
8. Create the version-only promotion commit directly from the candidate while
   keeping the ceremony, freeze/order, and scored evidence on its private sibling
   branch. Merge that sibling into `release-evidence/v0.1.0` with the promotion
   as first parent; allow only the exact bound ceremony/freeze/order files and
   approved evidence trees, and never point `main` or a release tag at the
   merge. Require promotion exact-SHA CI and fresh install/uninstall, then
   create, resolve, install, and remotely delete a clearly non-release annotated
   validation ref. Preserve the privacy-minimized attestation only on the
   evidence branch.
9. Only after every pre-release gate passes, create the annotated `v0.1.0` tag
   on the verified promotion SHA. Confirm its live pointer, CI, and fresh
   tag-based install/uninstall before completing the Goal; delete an unannounced
   private final tag if a postcondition fails.

## Next concrete milestone

Commit the reviewed `0.0.0` development candidate, then run the distinct
development model sentinels and complete matched 21-cell tuning matrix from
repository-external output directories. Keep all frozen matrix cells out of
tuning runs; their first model executions must be the scored executions.

## Evidence gaps

- Runtime skill wording has not yet passed representative three-arm development
  smoke, trigger thresholds, or the frozen holdout comparison.
- Trigger precision and recall are unknown.
- No controlled comparison currently establishes net benefit over bare GPT-5.6
  or upstream Superpowers.
- The prompt-author ledger, freeze, and seed ceremony have passed the unified
  no-model suite and adversarial review, but their one-shot production
  executions have not occurred.
- Formal one-shot prompt authoring, run-order seed generation, and freeze have
  not occurred.
- No frozen matrix cell, grader call, hidden oracle, or aggregate exists.
- Fresh private-source installation and tag installation have not occurred.
- Exact-promotion-SHA and temporary-validation-ref attestations have not occurred.

## Replan triggers

- Native Codex skill routing cannot reliably distinguish the three triggers.
- The Plan/Default/Goal behavior differs from the inspected Codex version.
- A development evaluation reveals broad-trigger overhead or a false completion.
- Official validators or install semantics require a packaging change.
- The full evaluation fails any hard gate or primary endpoint.

When a trigger fires, preserve the outcome and acceptance criteria, revise this
route, and keep the release version at `0.0.0`.
