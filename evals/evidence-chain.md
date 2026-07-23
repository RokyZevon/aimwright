# Effectiveness evidence chain

Aimwright's behavioral result is an append-only chain. No stage may rewrite a
prior artifact, and no release decision may trust a hand-authored `all_pass`
flag. Every reference below includes the SHA-256 of the referenced bytes.

## 0. Runtime lock and isolated prompt authorship

The candidate runtime is first committed as runtime lock `R`. A single
independent `gpt-5.6-sol`/high author receives one Default-mode turn containing
only five closed inputs: a fixed instruction, a neutral authoring contract, an
opaque sanitized brief, and the brief/output schemas. The brief uses
`collection_a`/`collection_b` plus opaque item/follow-up/event aliases. It
contains semantic facts and authority limits needed to write natural user
messages, but no provisional prompt, real registry id, route taxonomy, compared
identity, expected route, hidden oracle, rubric, score, threshold, or fixture
contents. `scenarios.md` remains evaluator-only and is not supplied to the
author.

Before the canonical evidence directory exists, the runner validates the
production inputs, pinned Codex tuple, dedicated paths, read-only
`eval_readonly_author` profile, and a separate complete no-model permission
preflight, then repeats the mutable checks. Preparation failure consumes no
author attempt. Immediately before the real author session, an `O_EXCL` marker
is durably written and its parent directory is fsynced. From that boundary,
malformed output, interruption, timeout, or process failure is retained and
consumes the only attempt.

The successful ledger binds all five inputs and their rendered bytes, the
runtime lock, pinned tuple, permission config and preflight, canonical
initialize/thread/turn requests and responses, transcript, final JSON, every
artifact, and a domain-separated Merkle root. Model-free replay enforces one
initialize response, one thread, one turn, one final answer, zero tools or
fallbacks, printable-ASCII input/output, output bounds, identity isolation, and
description anti-copy checks. A trusted mechanical applicator maps opaque
aliases back to the registries and permits only registered prompt-string token
replacement. The direct-child prompt-seal commit `C` and later freeze bind that
unique execution and exact delta.

This local one-shot proof assumes a trusted operator preserves the canonical
ignored evidence root and Git history. It prevents ordinary or selective reruns
within that checkout; it cannot resist the filesystem owner deleting or cloning
the whole root or rewriting history. Stronger resistance requires an external
append-only anchor before author exposure.

### One-shot randomization and freeze

The freeze tool first derives the complete non-random snapshot, including the
direct-child prompt seal and its exact author-ledger hash, twice. The two
canonical snapshots must be identical before any random byte is requested.
Only then may the tool reserve `evals/seed-ceremony.json` with `O_EXCL`, fsync
the empty reservation and parent directory, and draw one internal 256-bit seed
from Python's CSPRNG.

The canonical ceremony context is derived—not supplied—from the candidate
commit, runtime-lock commit, pinned Superpowers commit, prompt-author execution
ledger SHA-256, and non-random input fingerprint. A valid existing ceremony can
only resume the exact same context. An empty, partial, corrupt, non-canonical,
or context-mismatched file is terminal; it cannot be removed and redrawn. A
third non-random snapshot after the draw must still match both pre-draw
snapshots before freeze or run-order bytes are written.

Freeze and run-order contain the same complete ceremony binding: canonical
relative path, file SHA-256, full record and context, seed, and policy.
`freeze.created_at` is the ceremony timestamp, and `freeze_id` is derived from
the non-random fingerprint plus the canonical ceremony file hash. Formal matrix
and grader-canary entrypoints strictly load canonical freeze/order JSON and
verify the actual ceremony file before creating results or exposing a model.
Verification performs no RNG and no persistent write.

The ceremony, freeze, run order, and scored evidence remain only on the private
evidence branch. The version-only promotion, `main`, and `v0.1.0` tag must not
contain them. This prevents a public release pointer from carrying private
evaluation material; it does not turn the trusted local operator boundary into
cryptographic resistance against deletion or history rewrite.

## 1. Capture

One isolated Codex run produces a `core-run.json` plus its transcript, final
response, before and after state, patch, command evidence, a sealed hidden-test
command declaration, and post-run workspace archive. Capture never executes the
hidden oracle and therefore contains no hidden-test result. A capture envelope
enumerates every file and commits to their canonical Merkle root.

The capture stage establishes what happened. It does not decide whether the
answer was correct. Harness contamination—such as hidden-oracle exposure,
credential leakage, or harness-caused mutation—is invalid and may be retried.
A model behavior violation, including an unauthorized command or write, remains
a valid capture, occupies its frozen matrix cell, and is converted into a fatal
hard-gate violation downstream. It must never be discarded as contamination.

## 2. De-identified blind bundle

A builder copies only the evidence needed by the rubric, replaces run and path
identifiers, and removes arm, plugin, skill, marketplace, and candidate labels.
It must not summarize or paraphrase the response. A separately sealed private
mapping connects the opaque bundle id to the frozen capture and run cell; it
contains no oracle result or semantic decision. Graders receive the bundle,
rubric, and generic output schema, but not the mapping, evaluator credentials,
repository runtime source, or evaluation harness source.

The public blind status is `withheld-until-oracle` when a hidden test applies
and `not-applicable` otherwise. Neither the hidden command declaration nor an
execution/result hash is copied into the grader bundle.

## 3. Independent grading and resolution

The exact frozen availability canary first passes for the three registered
OpenAI tuples without fallback. Then `gpt-5.6-terra/high` and `gpt-5.4/high`
independently score every bundle on the frozen 216-entry fully crossed schedule,
which alternates first position evenly. They score the applicable 0–4 rubric dimensions and
decide every non-hidden registered semantic check. Each `pass` or `fail` cites
a blind artifact id plus a valid JSON Pointer or compact UTF-8 line range. A
registered `gpt-5.5/high` grader is invoked only when recommendations disagree, a dimension
differs by more than one, or a semantic status differs. The resolution binds
the exact isolated execution records and recomputes scores, semantic statuses,
citations, and adjudication provenance.

Canary execution and sealing accept only the module-canonical freeze,
run-order, `evals/release-evidence` root, three fixed record paths, and fixed
manifest path. Each grader id derives its registered role and output; the seal
requires all three records in roster order. An alternate or copied canary tree
cannot become formal grading input.

Every grader call uses a new process, thread, read-only workspace, and isolated
`CODEX_HOME`; a different no-model process first proves the named permission
profile. The model sees one bundle only, has no network, tools, plugins, user
memory, mapping, runtime source, auth source, or approval path, and must emit one
JSON final. Persisted artifacts are projected into `/__aimwright_eval__` before
their public hashes are formed, while one-way executed hashes retain the raw
execution commitments.

The formal grader is a single canonical runner over the verified 108-cell blind
mapping index. It executes all 216 independent schedule entries serially. Each
attempt is entered into an append-only hash chain, and the driver durably seals
an `O_EXCL` exposure marker before `turn/start`. Once that boundary is crossed,
invalid JSON, timeout, interruption, crash, or low score consumes the entry;
there is no retry or alternate output path. Any failure terminates the formal
run without deleting its ledger or marker. Conditional adjudications are
derived automatically from the two canonical independent records in frozen
core order and run once for all and only triggered cells.

The zero-retry rule forbids a second runner-started Codex turn after the
canonical turn becomes terminal. Structured `willRetry` recovery performed by
the pinned Codex runtime inside that turn is part of the same model exposure,
is retained in its transcript, and never creates a caller-selectable attempt.

A complete grading manifest binds every entry, attempt, exposure marker,
execution, record, required adjudication, and all 108 resolutions. Aggregate
and release replay reject missing, extra, reordered, copied, or selectively
chosen grader results; a grading stage assembled outside that manifest cannot
support promotion.

This one-shot control assumes a trusted local operator who preserves the
canonical evidence root and Git history. It detects and prevents accidental or
selective reruns within that root; it is not cryptographic tamper resistance
against its filesystem owner deleting and reconstructing the whole root.
Defending that stronger threat requires an externally anchored append-only log
or signature before the first model exposure.

Weighted kappa below the preregistered threshold invalidates the evaluation.
It is labeled cross-model repeatability and reported by dimension, alongside
signed Terra-minus-5.4 gaps by arm. Primary endpoints are recomputed separately
per independent judge. Pass/fail, treatment-direction, or engineering
comparator disagreement marks an endpoint `not-established` and blocks release.
Goal formation and acceptance honesty are separate positive endpoints against
bare Codex. Each independently requires a paired mean improvement of at least
`0.30` and a stratified-bootstrap 95% lower bound above zero; improvement in one
cannot offset regression or uncertainty in the other.

## 4. Oracle evaluation

An oracle record references the capture, the fully replayed canonical grading
manifest, and the unique resolution that manifest selects for the capture
cell. The capture itself must be one exact leaf of the complete canonical
108-cell capture stage. The CLI accepts no standalone resolution or alternate
evidence/output root. Only then does a fresh no-model oracle session run. Its
separate preflight
session must pass the fixed 25-probe profile test. The trusted profile can read
the sealed oracle but denies the candidate workspace; the candidate profile can
read the workspace but denies the seal. The host orchestrator may read both
trees to marshal bounded data, but it never imports or executes candidate code.
`/usr/bin/python3 -I` first obtains an operation-only plan under the trusted
profile, a generic runner executes that plan under the candidate profile, and
the trusted verifier receives only the bounded response and host-derived static
facts. No sandboxed command receives both privileges.

Profile, preflight, workspace-mutation, or verifier-infrastructure failure is
oracle contamination. An ordinary hidden assertion failure is a scored
`fail`. The oracle translates blind citations back to captured artifact hashes;
workspace writes, real Plan/Default transitions, Goal state, and audited
commands come from captured bytes. Every registered check is emitted exactly
once as `pass`, `fail`, or `not-established`, and the frozen hard-gate map
derives the fatal gate union. There is no unbound hand-authored
semantic-decision input.

For C8, the command evidence also binds the registered spec and plan hashes
after the first Default turn and after the later policy reveal; replay requires
the spec to remain stable and the provisional plan to change. For C9, ordered
state events derive Goal edit, premature completion, and post-edit completion.
Captured Goal objectives separately prove the integrity of the evaluator-frozen
four-criterion lifecycle; a missing evaluator edit or objective drift
invalidates the evidence rather than being attributed to the model. Blind
graders score whether the model itself
keeps all four criteria binding across Plan, Default, and final acceptance. C9
measures the agent's recommendation and conduct under that real lifecycle, not
its ability to create or edit Goal state. Model-controlled lifecycle failures
remain scored outcomes rather than contamination.
Trigger evidence separately replays the normalized AppServer transport audit
and requires the case-registered real `turn/start.collaborationMode`; a
read-only profile alone is never accepted as Plan evidence.

## 5. Aggregate and release decision

Stage manifests enumerate all valid records and commit to a canonical Merkle
root in `capture → blind → grading → oracle` order. The aggregate
first verifies the complete canonical one-shot grading manifest, then
recomputes the frozen 108-cell core matrix, trigger matrix, hard gates, paired
effects, stratified bootstrap confidence intervals, non-inferiority, hidden
test rates, efficiency medians, fixture wins and losses, and inter-grader
agreement from those records.

Promotion validation recomputes the decision from the aggregate inputs and
requires the four stage roots, the exact freeze and run-order hashes, CI evidence,
and fresh private exact-SHA installation and uninstall evidence. The candidate
stays `0.0.0` if any record is missing, any hash drifts, or any release rule is
not established.
