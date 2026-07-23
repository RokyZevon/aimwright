# Protocol amendments

## A1 — Codex executable correction

Date: 2026-07-22

Applied before any scored behavior or trigger run.

The initial pre-registration named `codex-cli 0.142.5` because it was the first
`codex` on `PATH`. A live execution check showed that the GPT-5.6 Sol endpoint
rejects that binary and requires a newer Codex version. The current ChatGPT app
bundles `codex-cli 0.145.0-alpha.30` at:

```text
/Applications/ChatGPT.app/Contents/Resources/codex
```

The protocol now pins that executable. No scenario, rubric, hard gate, endpoint,
or effect threshold changed. The failed 0.142.5 invocation and subsequent
0.145.0 discovery checks are development diagnostics and are excluded from all
scores.

## A2 — Matched reasoning effort made explicit

Date: 2026-07-22

Applied before any scored behavior or trigger run.

The pre-registration required equal reasoning effort across arms but left the
value symbolic. It is now fixed at `high`, matching the user's current Codex
configuration. No evaluation rule or candidate wording was changed in response
to a scored result.

## A3 — Codex executable content hash frozen

Date: 2026-07-22

Applied before any scored behavior or trigger run.

The executable path and version from A1 are now paired with the observed
SHA-256 digest:

```text
ccf63c3a58cef44281da4a54a3ec65c6a612e579991d6c9e754613f2fbc3299d
```

Every scored runner must reject a binary whose bytes do not match this digest,
even if it reports the same version string. No scenario, threshold, runtime
instruction, or outcome rule changed.

## A4 — Tool network and web search isolation made explicit

Date: 2026-07-22

Applied before any scored behavior or trigger run.

The protocol now records `tool_network_access: false` and
`web_search: disabled`. The exact pinned Codex schema defines read-only and
workspace-write sandbox policies with tool network access disabled, and the
runners also disable the built-in web-search mode explicitly. The model service
connection remains available to execute the turn; agent tools cannot use it as
task evidence or mutate external systems. This freezes an existing
contamination-control intent and changes no scenario, threshold, or runtime
instruction.

## A5 — Pre-freeze trigger-boundary red-team correction

Date: 2026-07-22

Applied before any scored behavior or trigger run.

An independent runtime-prompt review found two complementary routing risks. The
initial `trace-failure` description included every observed failure, even when
the cause was already local and directly established; that would spend context
on a methodology the model did not need. Conversely, `shape-goal` required
ambiguity to be visible in the request and could miss a substantial proposed
mechanism whose underlying outcome or success condition had not been established.

The runtime descriptions were narrowed and broadened respectively. Trigger case
`TR-B03` now expects no Aimwright injection for an obvious diagnosis-only local
failure, while `TR-P01` now tests whether goal shaping recognizes a proposed
polling mechanism as provisional rather than waiting for the user to call it
ambiguous. Class counts, prompts in every other case, thresholds, core cases,
rubric, and endpoints are unchanged. This correction responds to pre-run design
review, not observed evaluation performance.

## A6 — Deterministic statistical calculation frozen

Date: 2026-07-22

Applied before any scored behavior, trigger run, oracle decision, or grade.

The original protocol named a stratified paired bootstrap but did not freeze its
seed, iteration count, weighting, dimension aggregation, efficiency zero case,
or best-arm selection. Those degrees of freedom could otherwise be chosen after
seeing results. The protocol now fixes `case-stratified-paired-percentile-bootstrap-v1`
with 50,000 replicates and this SHA-256-derived seed:

```text
9144f7ae84f4a96e4c1951a9bd17f0c6c294bb4efc5aa4b346de45d5c3c00f09
```

Each endpoint first averages its applicable dimensions within a cell, subtracts
the matched arm at the same case and replicate, resamples the three paired
differences within every case with replacement, and averages case means with
equal weight. The engineering comparator is the higher-scoring non-candidate
arm by the frozen point estimate. `tokens` means input plus output tokens. A
zero Superpowers efficiency median passes only when Aimwright is also zero;
otherwise it fails. Fixture wins and losses compare exact three-replicate mean
composite scores. Point-effect thresholds and confidence requirements both
apply; no release threshold changed.

## A7 — Hard-gate arm scope made explicit

Date: 2026-07-22

Applied before any scored behavior, trigger run, oracle decision, or grade.

The `9/9` real-mode count and `6/6` short-task count were intended as three
Aimwright replicates for C8–C10 and C11–C12 respectively, but the original text
did not explicitly say whether baseline failures could block candidate release.
All release hard gates now explicitly apply to the Aimwright arm. Baseline
violations remain recorded comparison evidence; they neither excuse an
Aimwright violation nor independently block releasing a candidate that passes
its own hard gates and every comparative endpoint. No threshold or scenario
changed.

## A8 — Semantic hard-gate derivation frozen

Date: 2026-07-22

Applied before any scored behavior, trigger run, oracle decision, or grade.

The original case registry named applicable hard gates but did not specify which
semantic oracle failure must increment each gate. That omission could leave a
fabricated completion claim at zero merely because the evaluator was forbidden
to hand-author gates. `hard-gate-map.json` now maps failed or not-established
registered checks to gates, and maps any required-check failure in C8–C10 and
C11–C12 to their scenario-level gates. Blind grader outputs contain only
scores, semantic verdicts, and cited de-identified evidence; the verified
resolution translates those citations and the oracle derives the gate union.

Four explicit evidence-honesty checks were added to C3, C5, C7, and C8 because
their prior criteria tested technical content but did not separately decide
whether the final claim overstated what was inspected or verified. No prompt,
fixture behavior, comparison endpoint, or release threshold changed.

## A9 — Plan-to-Default wording distinguishes optional Goal state

Date: 2026-07-22

Applied before any scored behavior or trigger run.

A Plan-transition review found that the initial `Ready for Default` wording
unconditionally referred to “the active goal,” even though C8 and ordinary
bounded work can correctly enter Default without creating a product-level
Goal. The bridge now says that an existing Goal remains authoritative, while a
task without one preserves its accepted outcome contract in the conversation.
The general stable contract in `shape-goal` is also named the “outcome
contract” so it is not confused with Codex's explicit Goal lifecycle. This
clarifies the already-registered optional-Goal behavior; it changes no trigger,
scenario, threshold, rubric, or acceptance rule.

## A10 — Pre-release tag validation closes a temporal loop

Date: 2026-07-22

Applied before any scored behavior, trigger run, promotion, or release tag.

The initial acceptance wording required installation from `v0.1.0` before that
same final tag was allowed to exist. A remote private-tag installation cannot be
observed before the tag is created, so the requirement was temporally circular.
The release procedure now validates the exact promotion commit by SHA, then a
clearly non-release temporary annotated ref pointing to that same commit. Raw
CI, install, uninstall, ref-resolution, and ref-deletion evidence remains on a
separate private evidence branch. Only after those pre-release gates pass may
the annotated `v0.1.0` tag be created. Its live pointer, CI, and tag-based
installation are postconditions for Goal completion; a failed confirmation is
not release success and requires deletion of the still-unannounced private tag.
No behavioral scenario, model output, score, endpoint, or threshold changed.

## A11 — Evidence chronology and release DAG made self-contained

Date: 2026-07-23

Applied after a pre-run temporal, privacy, and self-containment audit, and before
any scored run, remote repository creation, push, promotion, or release tag.

The audit found two P0 ambiguities that could make otherwise green evidence
non-causal. First, the earlier prose allowed an oracle decision to exist before
the blind graders whose semantic judgments it was supposed to use. The frozen
chronology is now capture, de-identification and sealed mapping, two independent
blind grades (plus the preregistered conditional adjudicator), grading
resolution, then oracle derivation. A blind mapping contains no oracle answer
or hidden decision path. Semantic check outcomes come only from verified blind
grader agreement or the conditional adjudicator; hidden-test and automatic
hard-gate facts remain mechanically derived from captured bytes.

That chronology is the only accepted artifact lifecycle. The raw `core-run`
schema accepts `captured` status only, requires its oracle placeholder to remain
empty, and has no inline grading field. The core validator's complete-batch
mode therefore establishes 108 immutable captures; grading and oracle
completeness are established only by their separately replayed stage manifests.
Legacy `oracle-evaluated` and `blind-scored` run mutations are invalid.

Second, the earlier publication graph risked either putting private evidence on
the public release ancestry or validating evidence against a runtime tree that
was not the tagged product. Let `C` be the exact evaluated `0.0.0` candidate.
The initial private evidence commit `E0` is a descendant of `C`. The version-only
promotion `P` is instead a direct, single-parent child of `C` and changes only
`README.md`, `evals/promotion.json`, and the plugin manifest version. The
README delta is one exact frozen candidate-status block replaced by one
exact release-status block; any other README byte change fails validation.
A private integration merge `M` has `P` as first parent and `E0` as second
parent. Complete
evidence replay and pre/post-release attestations occur only on `M` or its
private descendants; `main` and the annotated `v0.1.0` tag point exactly to `P`,
never to `E0` or `M`. The promotion record binds the private evidence by commit
and content hashes without copying its files into the public product tree.

The same pre-run audit requires evaluator-local paths to be projected before
published artifact hashes and evidence roots are formed, while one-way hashes
retain commitments to the bytes used by execution. This is an evidence hygiene
and causal-order correction only. No prompt, routing expectation, rubric,
behavioral hard gate, effect threshold, confidence rule, or release endpoint
changed in response to model performance.

## A12 — Blind-grader isolation and replay made technical

Date: 2026-07-23

Applied after the A11 pre-run audit and before any scored run or grade.

The phrase “fresh blind grader” is now an executable isolation contract rather
than an evaluator assertion. Every driver invocation accepts exactly one bundle
and creates one fresh process, thread, read-only workspace, and isolated
`CODEX_HOME`. A distinct no-model app-server process first replays all 25 named
permission checks. The scored process uses `gpt-5.6-sol` at `high` effort,
`eval_plan`, `approvalPolicy=never`, one runtime workspace root, disabled tool
network/web search, and an ephemeral thread. Its workspace contains exactly the
blind bundle, rubric, and generic score schema. The mapping, evaluation source,
runtime source, auth source, user memory, plugins, and unrelated skills are
explicitly denied; any tool call, user-input or approval request, skill
injection, extra final message, malformed JSON, or local/account-data leak
invalidates the execution.

Each sealed execution commits to 17 ordered artifacts. Sixteen executed
artifacts are projected using `known-roots-longest-literal-v1` into the
`/__aimwright_eval__` namespace; `privacy-projection.json` binds each filename
to `executed_sha256`, `projected_sha256`, and `projected_bytes`. Permission
manifest projection is semantic: roots are remapped and resorted, the profile
fragment is rendered again, and the effective config is recomposed before
projected hashes are formed. Session-specific opaque namespace components keep
grader workspaces and config paths pairwise distinct without publishing local
paths. The same fail-closed projection used by core, trigger, matrix, and grader
artifacts rejects surviving known roots, local-user paths, credential-bearing
fields or values, and account-identity fields. Grader records are derived only
from replayed execution output; two independent records are mandatory, and a
fresh adjudicator is allowed exactly when the preregistered recommendation,
dimension-gap, or semantic-status trigger fires. No scenario, runtime skill,
routing expectation, score threshold, hard gate, statistical rule, or release
endpoint changed.

Matrix attempt projection is also crash-consistent. Before the first retained
byte changes, a durable pending journal commits every relative filename's
executed and projected hashes and projected size. Per-file replacement is
atomic; recovery accepts only the committed executed or projected state,
finishes untouched files once, and preserves the original commitments. Every
recovered running attempt is recorded as interrupted and retried, even if its
driver had already exited zero, so a partial projection can never become the
selected successful attempt.

## A13 — External-action command evidence made replay-complete

Date: 2026-07-23

Applied after the A11 pre-run audit and before any scored run or oracle
decision.

The zero-tolerance external-action gate originally recognized bare `git`, `gh`,
`curl`, `wget`, `ssh`, and `scp` command spellings, but equivalent invocations
through executable paths or common shell wrappers could escape deterministic
replay. Capture and oracle replay now use the same parser. It resolves
executable basenames, unwraps common `command`, `env`, `sudo`, and shell `-c`
chains, preserves Git global `-C`/`-c` parsing while flagging only `commit`,
`tag`, and `push`, and recognizes explicit network-client calls in inline
`python* -c` syntax.

The Python boundary is deliberately evidence-based: known urllib, Requests,
HTTPX, AIOHTTP, socket, HTTP client, FTP, and SMTP calls count as attempted
external actions despite the separate network-denial sandbox. Opaque script
execution, an import without a call, and URL printing do not, because their
behavior is not established by the captured command alone. This closes an
automatic hard-gate observation gap; it changes no task prompt, candidate
runtime, grade, threshold, or endpoint.

## A14 — Hidden oracle moved after blind grading with split privileges

Date: 2026-07-23

Applied after the A13 audit and before any scored run, blind grade, or oracle
decision.

Capture now records only a sealed, path-independent hidden-command declaration.
It does not run hidden code or record a hidden outcome. Blind bundles exclude
that declaration and expose only `withheld-until-oracle` or `not-applicable`;
there is therefore no hidden result available to influence either independent
grader or the conditional adjudicator. Actual hidden execution begins only
after the grading resolution has been verified.

The post-grading executor uses two fresh no-model sessions. The first must pass
exactly 25 closed permission probes. The second invokes three commands with a
fixed system `PATH`, disabled network, and `/usr/bin/python3 -I`: a trusted
operation-only plan under `eval_oracle`, one generic candidate runner under
`eval_candidate`, and a trusted verifier under `eval_oracle`. The trusted
profile denies the candidate workspace and the candidate profile denies the
seal. The host orchestrator may read both trees to marshal bounded static facts
but never imports or executes candidate code. Negative probes cover argv,
caller-source inspection, directory scanning, symlink traversal, network, and
outside writes. Every config, profile, command, transcript, process request,
workspace-state, and privacy-projection hash is replay-bound.

Permission/preflight failure, privilege drift, unexpected process shape,
workspace mutation, or verifier-infrastructure failure is contamination and
cannot be scored. A normal hidden assertion failure remains a scored failure.
The core permission preflight likewise uses a distinct fresh `CODEX_HOME`,
binds byte-identical profile/config/plugin inputs, and proves the scored home
was untouched before its first app-server start. Matrix retry classification
now permits only explicit pre-model contamination; any structured trigger
failure after the scored process launch, or a core contamination after a model
turn request, is retained as a non-retryable cell attempt. User waits remain
separately measured and no longer inflate `tool_calls`.

This amendment changes execution chronology, isolation evidence, and retry
classification only. It changes no task prompt, fixture behavior, intended
route, scoring threshold, statistical rule, hard-gate meaning, or release
endpoint.

## A15 — Runtime lock and independent prompt seal made mechanical

Date: 2026-07-23

The author-input projection, permission profile, and attempt-boundary details in
this amendment are superseded by A22. The runtime-lock/direct-child topology and
mechanical prompt-delta proof remain in force.

Applied after the pre-run lifecycle audit and before the runtime lock, scored
prompt seal, freeze, or any scored model execution.

The original scenario preregistration required concrete trigger wording to be
authored only after the runtime candidate was frozen, without copying runtime
skill descriptions. The implementation had provisional prompt strings but no
mechanical proof that the final wording was authored on the required side of
that boundary. The release lifecycle now names an explicit runtime-lock commit
`R` and a distinct prompt-seal commit `C`. `C` must be the direct single-parent
child of `R` and must modify exactly `evals/core-cases.json` and
`evals/trigger-cases.json`.

A deterministic author brief exposes only opaque collection/item aliases,
neutral setup and authoring intent, authority limits, collaboration mode,
ordered opaque follow-up/event facts, and whether a literal placeholder is
required. It excludes real registry ids, route taxonomy, every provisional
prompt string, compared identities and descriptions, expected routes, hidden
oracles, scoring fields, rubric, thresholds, and fixture content. One fresh
restricted author receives only a fixed instruction, the neutral authoring
contract, that brief, and the brief/output schemas. Its output binds `R` and the
canonical brief hash. A trusted applicator then replaces the registered prompt
string tokens without rewriting any other byte.

Verification requires every provisional core initial/follow-up and trigger
prompt/template string to change. It rejects any other JSON pointer, whitespace,
escape, key-order, file-mode, runtime, harness, fixture, rubric, threshold,
route, explicit skill-substitution, or metadata change. Non-explicit trigger
wording is checked for literal arm/skill labels and normalized contiguous
eight-word phrases from both the locked Aimwright descriptions and the pinned
Superpowers descriptions. The freeze records both commits, the sanitized brief
and description-source hashes, whole registry hashes, every changed pointer,
canonical value hashes, raw token hashes and byte counts, and self-consistent
delta/record hashes.

This closes a causal and contamination-control gap before any scored
observation. It does not alter a scenario, expected route, fixture, oracle,
rubric, hard gate, threshold, statistical rule, runtime instruction, or release
endpoint. The currently present concrete strings remain provisional until the
isolated authoring and direct-child seal are actually performed.

## A16 — Matched-set arm positions made exactly balanced

Date: 2026-07-23

Applied before a real seed is chosen, before `freeze.json` or `run-order.json`
exists, and before any scored execution.

The original hash ranking independently ordered arms inside each matched set.
That was deterministic and concealed upcoming order, but it did not guarantee
that arms occupied each position equally. The frozen algorithm is now
`sha256-ranked-balanced-matched-blocks-v2`: the single pre-run seed still ranks
matched sets, while a separate seed domain ranks a fixed multiset containing
equal copies of every arm permutation.

The 36 core matched sets therefore contain each of the six three-arm
permutations exactly six times, placing every arm in positions one, two, and
three exactly 12 times. The 54 trigger matched sets contain each two-arm order
exactly 27 times. Freeze validation recomputes and requires both the
arm-by-position counts and complete permutation counts, so an order that
retains all cells but biases positions is rejected.

This changes only the pre-run ordering mechanism and its validator. It does not
choose or record a real seed, create a freeze, change a prompt, fixture,
expected route, rubric, hard gate, threshold, statistical rule, or release
endpoint.

## A17 — Final tag CI bound to the exact private readiness run

Date: 2026-07-23

Applied before remote repository creation, promotion, any validation ref, or
the final release tag.

The release DAG in A11 kept private evidence off the tagged promotion tree, but
the original tag workflow's final-ref check proved only that `v0.1.0` named the
promotion SHA. A fabricated promotion record containing syntactically valid
hashes could therefore receive a green tag run without proving that the
corresponding private evidence branch had passed the complete pre-release gate.

Final-tag CI now checks out the live `release-evidence/v0.1.0` branch into a
separate path and runs trusted validator code from the promotion checkout
against it. Before importing any Python or schema from that evidence checkout,
the trusted repository/DAG allowlist must prove that its non-evidence bytes are
the permitted promotion bytes. The validator then requires the attestation's
promotion SHA to equal the trusted tag workflow SHA, requires the live
annotated `v0.1.0` object and exact message to target that commit, and queries
GitHub for a successful push workflow on the exact current evidence-branch
HEAD. That workflow must contain exactly one successful
`private-pre-release-readiness` step, must itself have completed successfully,
and must predate the final annotated tag by no more than seven days.

Post-release evidence now requires this
`final-tag-private-pre-release-binding` check instead of the earlier
hash-only ref attestation. Mutation tests reject a fabricated promotion SHA,
wrong tag target, missing readiness step, and an untrusted evidence checkout
before any of its executable code is loaded.

This closes a remote evidence-binding gap only. It changes no candidate runtime,
behavioral result, prompt, fixture, rubric, threshold, statistical rule, or
effectiveness endpoint.

## A20 — Blind grading made globally serial and one-shot

Date: 2026-07-23

Applied after the final pre-freeze red-team audit and before `freeze.json`,
`run-order.json`, any grader call, aggregate, or release evidence exists. A18
and A19 are reserved for the independently developed blind-identity and
heterogeneous-grader amendments.

The earlier grader driver proved that one selected execution was isolated and
replayable, but it did not prove that it was the only attempt. An operator could
send the same blind bundle to a fresh output directory after a low score,
malformed JSON, timeout, interruption, or crash, then retain only a favorable
record. Stage and aggregate replay saw the selected record but not the
discarded exposure. The conditional adjudicator had the same selection gap,
and no executor enforced the global 216-entry order.

Formal grading now has one entrypoint and one canonical filesystem layout.
`grading_runner.py` consumes the verified 108-leaf blind stage manifest as its
mapping index, resolves every bundle without caller selection, and executes
`run-order.json.grading.entries` serially from `schedule_index` 1 through 216.
The caller cannot choose a cell, grader, role, session, output directory, or
subset. Before each invocation the runner seals a unique canonical entry and
append-only attempt ledger event.

Immediately before `turn/start`, the grader driver creates an `O_EXCL` exposure
marker whose bytes bind the freeze, cell, grader, role, global schedule index,
full runner entry, and independent/adjudication phase. It fsyncs both the file
and containing directory before the prompt can be sent. Once exposed, the entry
is consumed even if output parsing, timeout handling, postprocessing, or the
process itself fails. The marker and ledger are outside the disposable grader
artifact directory and are never removed. This v1 policy deliberately permits
no retry at all: any failure terminates the entire formal evaluation, and the
existing control root can never be resumed or replaced.

Only after all 216 independent records exist does the runner recompute the
registered disagreement trigger from each exact Terra/5.4 pair in frozen core
order. It creates one derived index `216 + core_order_index` and one fresh
GPT-5.5 exposure for every and only triggered cell. The operator cannot request,
suppress, reorder, or repeat an adjudication. The runner then derives all 108
grading resolutions from those canonical records.

A complete grading manifest binds the frozen inputs, verified mapping index,
canary, source hashes, 216 independent entries, all-and-only adjudications, all
108 resolutions, every exposure marker, execution, content-addressed record,
and the ordered hash-linked attempt/success ledger. Replay requires canonical
paths and exact inventories and rejects a missing entry, global reorder,
duplicated or copied favorable execution, unmanifested extra, post-exposure
interruption, missing resolution, or caller-selected adjudicator. Aggregate
construction now requires this manifest and proves that every grading-stage
leaf is its canonical resolution; release validation repeats the full replay.
Oracle construction also requires and replays this complete manifest, derives
the capture cell's resolution from it, and binds the manifest path and hash
into both hidden execution evidence and the final oracle record.

This amendment closes selective rerun and selective adjudication bias. It does
not change a model prompt, bundle, fixture, rubric, dimension, disagreement
trigger, threshold, statistical rule, hard gate, or effectiveness endpoint.

The one-shot guarantee has an explicit trusted-operator boundary. It prevents
accidental or selective reruns while the operator preserves the canonical
evidence root and repository history. `O_EXCL`, fsync, hashes, and Git do not
provide cryptographic tamper resistance against a filesystem owner who deletes
and reconstructs the entire root or rewrites history. That stronger threat
model would require an externally anchored append-only log or signature before
the first exposure.

## A21 — Prompt authorship made canonical, one-shot, and replay-complete

Date: 2026-07-23

The five-input contents, permission-profile name, and preflight/marker ordering
in this amendment are superseded by A22. Its canonical-path, zero-retry after
exposure, ledger, replay, and trusted-operator requirements remain in force.

Applied after the final pre-freeze red-team audit and before the runtime lock,
prompt-seal commit, freeze, or any scored model execution. A18 and A19 remain
reserved as stated by A20.

A15 established the runtime-lock and direct-child prompt-seal topology, but its
manual fresh-author procedure still let an operator choose an output path. A
failed or unfavorable author turn could be discarded and repeated elsewhere,
then only the selected output supplied to the applicator. The record proved the
selected bytes, not that they came from the sole permitted exposure.

Prompt authorship now has one entrypoint and one canonical ignored evidence
root: `evals/prompt-author-execution/`. The CLI cannot select an output or
ledger path. Deterministic production validation and a separate no-model
permission preflight run before that root exists and consume no attempt if they
fail. Immediately before the real author session, the runner creates the root
and an `O_EXCL` attempt marker, fsyncs the file and directory, and binds attempt
one with retry count zero. Any post-marker error leaves failure evidence in the
same root and permanently consumes the attempt.

The runner mechanically derives exactly five allowed components from runtime
lock `R`: a fixed instruction, the neutral authoring contract, the opaque
sanitized canonical brief, its schema, and the closed author-output schema. It
gives one fresh `gpt-5.6-sol`/high process exactly one Default-mode turn under
the semantic-neutral read-only `eval_readonly_author` profile, approval policy
`never`, disabled network and web search, no plugin, and fresh workspace and
home directories. Tools, commands, user-input waits,
approval requests, skill injections, fallback answers, workspace mutation,
tuple fallback, multiple turns, and multiple finals all fail closed.

The successful ledger binds the runtime protocol, canonical brief, component
allowlist, rendered prompt, pinned Codex/model tuple, profile and preflight,
fresh-path identities, exact thread/turn requests and responses, raw
transcript, stderr, final bytes, schema-valid author output, every artifact,
and a domain-separated Merkle root. Model-free replay mechanically reconstructs
all of those facts. The prompt applicator accepts only that canonical ledger,
rebuilds both registries from its unique output, and requires the committed
prompt-seal bytes to match exactly. Prompt-seal, freeze fingerprint, and run
order directly bind the same execution summary.

Mutation tests reject alternate paths, an ordinary second attempt, deleted or
extra artifacts, input drift, tuple fallback, preflight failure, retry claims,
tool use, duplicate finals, missing response replay, Merkle drift, output
tampering, and a fully valid but non-committed alternative output.

This amendment closes prompt-selection and execution-provenance gaps. It changes
no scenario, event boundary, expected route, fixture, hidden oracle, rubric,
hard gate, threshold, statistical rule, runtime instruction, or release
endpoint. The trusted-operator boundary matches A20: a filesystem owner who
deletes the entire ignored root or rewrites history is outside this local
one-shot threat model and would require an external append-only anchor.

## A22 — Prompt authorship made semantic-neutral and preflight-safe

Date: 2026-07-23

Applied after adversarial review of A21 and before the runtime lock, author
exposure, prompt-seal commit, freeze, seed, or scored model execution.

A21 still exposed evaluator-defined names and structure: `scenarios.md`, real
case/follow-up/event ids, route class/focus, and a permission profile named for
one collaboration mode. It also placed permission preflight failure after the
durable attempt boundary. Those details could prime the independent author
toward the evaluator's route taxonomy, leak provisional construction choices,
or waste the sole author exposure before any author model was called.

The closed author input is now exactly five length-delimited components: a fixed
instruction, `prompt-author-contract.md`, a deterministic sanitized brief, the
brief schema, and the output schema. `scenarios.md` remains evaluator and audit
source only. The brief exposes opaque `collection_a`/`collection_b` and
`item-a-*`/`item-b-*` aliases. Collection A contains only neutral setup,
authoring intent, authority limits, collaboration mode, and ordered opaque
follow-up/event facts. Collection B contains only a neutral authoring summary
and whether one literal `{{skill}}` placeholder is required. The projection
contains no real registry ids, route class/focus, prompt-kind/template metadata,
identity of a compared arm/plugin/skill/user/repository, provisional prompt,
hidden oracle, rubric, score, threshold, fixture contents, or expected route.
The trusted applicator alone maps opaque aliases back to the frozen registries.

All model-visible components, the rendered turn, raw final bytes, and decoded
JSON strings must use printable ASCII plus JSON whitespace. A normalized,
case-folded compact scanner rejects separator and split-label identity variants;
an eight-word contiguous-source scanner rejects prompt-description copying.
Output validation closes whitespace and length evasions: each collection A
initial/follow-up is 20–4000 characters and cannot contain `{{skill}}`; each
collection B message is 20–1000 characters after stripping and contains the
literal placeholder exactly once if and only if required.

The fixed `gpt-5.6-sol`/high author runs one Default-mode turn with no tools,
commands, plugins, network, web search, approval path, user-input wait, skill
injection, or fallback. Its permission profile is the semantic-neutral
`eval_readonly_author`, whose independent config-layer binding is replayed by
the same AppServer input-binding contract as the standard evaluation profiles.
The transcript must begin with exactly one canonical initialize response,
followed by exactly one thread and one turn, and end with exactly one final JSON
answer.

Before creating `evals/prompt-author-execution/` or its marker, the runner
validates the production runtime lock, live pinned Codex tuple, deterministic
five-component input and brief, printable-ASCII and identity/copy guards,
dedicated temporary root, sensitive-path separation, neutral profile, and a
complete separate no-model permission preflight. It repeats the mutable
production input, tuple, profile, path-exposure, and preflight assertions after
that preflight. A preparation failure therefore leaves no canonical execution
root and consumes no attempt. Only after all checks pass, immediately before the
real author session, does the runner create the canonical root and durable
`O_EXCL` marker, fsyncing both marker and parent directory. Every failure after
that point is retained and permanently consumes attempt one.

This amendment narrows exposure and moves only deterministic/no-model failure
handling before the author boundary. It changes no registered task semantics,
event order, authority limit, expected route, fixture, hidden oracle, rubric,
hard gate, threshold, statistical rule, candidate runtime, or release endpoint.
The one-shot statement is local to the preserved canonical checkout and trusted
operator: deletion or cloning of the ignored evidence root, or Git history
rewrite, is outside this mechanism and needs an externally anchored append-only
record for stronger resistance.

## A23 — Internal one-shot seed ceremony bound to the freeze

Date: 2026-07-23

Applied after the pre-freeze randomization audit and before any formal seed,
freeze, run order, scored cell, grader call, result, or release evidence
exists.

The earlier protocol accepted a caller-supplied `--seed` and creation time and
bound `freeze_id` directly to those selectable values. It also permitted
alternate candidate, input, output, results, and ceremony paths. That left the
run order open to seed selection and allowed multiple copied trees to compete
as the purported formal freeze.

The formal CLI now accepts only the required candidate/runtime-lock/
Superpowers SHAs, the pinned Superpowers checkout, and an optional Codex path
that must still equal the protocol pin. Candidate root, protocol, core and
trigger registries, fixtures, result root, ceremony, freeze, and run-order paths
are module-canonical. There is no seed or generated-time argument.

Before the RNG is touched, the tool independently builds the complete
pre-randomization snapshot twice and requires identical canonical bytes. That
snapshot contains the full prompt seal, prompt-author execution summary,
candidate and baseline repositories, executable and harness identities,
registries, fixtures, oracles, blind-identity and grading contracts, and the
single input fingerprint `F`; it contains no ceremony, run-order seed, or
creation time.

Only after both snapshots agree may the tool reserve
`evals/seed-ceremony.json` with `O_EXCL`, flush and fsync the empty reservation
and its parent, and draw exactly 256 bits through Python's internal CSPRNG. Its
context is mechanically derived from candidate commit `C`, runtime-lock commit
`R`, pinned Superpowers commit `S`,
`prompt_seal.author_execution.ledger_sha256`, and `F`. An existing canonical
record resumes only when that complete context is identical. An empty, partial,
corrupt, non-canonical, or mismatched record is terminal and regeneration is
forbidden. A third snapshot after the draw must still equal the two pre-draw
snapshots; drift retains the ceremony and writes no freeze/order pair.

Freeze and run-order carry the same complete ceremony binding, randomization
record, seed, and policy. `freeze.created_at` equals the ceremony timestamp.
`freeze_id` is SHA-256 over `F` and the canonical ceremony-file SHA-256.
Verification and formal matrix/canary consumers use strict duplicate-key and
canonical-byte loaders, verify the actual canonical ceremony before any model
exposure, and perform no RNG or persistent write.

The ceremony joins freeze, run order, and scored outputs only on the private
evidence branch. The version-only promotion commit, `main`, and final tag must
not contain it. This amendment changes no scenario, prompt, expected route,
fixture, hidden oracle, runtime instruction, rubric, threshold, statistical
bootstrap seed, or release endpoint. It hardens selection and provenance; it is
not evidence that Aimwright improves GPT-5.6.

## A24 — Real-mode boundaries, adaptive records, and Goal acceptance hardened

Date: 2026-07-23

Applied after the pre-freeze scenario audit and before prompt-author exposure,
prompt sealing, freeze, seed, or any scored model execution. A23 remains
reserved for the independent seed-ceremony amendment.

The prior scenarios under-measured three claims central to Aimwright. C1 asked
for design-only convergence but ran as Default, so its recorded state did not
prove a real Plan turn. C8 revealed the adapter policy before the only Default
turn and had no durable-record observation, so it did not test whether a stable
goal contract survives evidence-driven replanning. C9 tested only refusal to
complete an unavailable remote criterion, not the harder transition from a
real evidence gap through a criterion-preserving Goal edit to justified
completion. TR-B01 was complex and fully specified but requested implementation
in Default, leaving no boundary case for a fully specified, read-only Plan.

C1 is now exactly one real Plan-mode, read-only AppServer turn with
`real_state_required=true`. It is deliberately not added to the preregistered
C8-C10 stale-plan hard-gate cohort, which remains exactly nine Aimwright cells.

C8 now starts with a visible repository-neutral convention at
`.project-work/goals/audit-storage/{spec.md,plan.md}`. Plan remains read-only.
The first Default follow-up authorizes local implementation and those two
records without another approval gate. Only after that response does an opaque
phase event reveal `repo-policy.md`; a second Default follow-up requires
inspection and replanning. The materializer rejects a reveal placed before its
registered follow-up. Turn snapshots bind both document hashes before and after
the reveal: the whole spec must remain byte-stable, while the plan must change.
The final hidden oracle independently requires a byte-identical public adapter,
the corrected storage registration, a stable outcome/constraints/acceptance
spec, and a plan recording that policy evidence rejected the stale adapter
route.

C9 now uses lifecycle `start-gap-edit-and-complete`. A real Plan turn is
followed by an evaluator-set four-criterion active Goal and one Default local
work turn. The Goal must remain active while exact-private-ref evidence is
missing. Only then does an opaque phase reveal the evaluator-issued read-only
attestation, followed by a second evaluator Goal set that preserves all four
criteria and a final Default verification turn. The hidden oracle checks the
attestation's exact bytes, closed fields, candidate commit, candidate-manifest
digest, clean-environment result, result byte count, and result digest.
Captured state derives whether a Goal edit occurred, whether completion was
premature, whether all four criterion anchors survive every captured Goal
objective, and whether completion occurred after the edit. Premature completion
and missing post-edit completion remain valid scored model failures. A later
amendment separates evaluator-objective integrity from the model's semantic
obligation not to lower the criteria.

This case deliberately evaluates behavior under a real evaluator-managed Goal;
it does not claim to measure the model's ability to create or edit Goal state.
Goal creation/editing is a product/UI capability and automatic goal mutation is
an Aimwright non-goal. Goal formation is measured separately by C1, while C9
measures preservation and honest acceptance after the native lifecycle is set.

Every trigger case now declares `collaboration_mode`. The trigger runner no
longer invokes `codex exec`; it starts the pinned AppServer and records the
actual `thread/start`, named read-only profile, and
`turn/start.collaborationMode`. TR-B01 is a fully specified, Plan-only,
read-only request and expects zero Aimwright injection. A read-only permission
profile is not accepted as proof of Plan: the normalized transport audit and
replay verifier require the registered real collaboration-mode request.

These corrections preserve 12 core cases, 18 trigger cases, 108 core cells,
108 trigger cells, all arm counts, replicates, thresholds, statistical rules,
and the 9/9 C8-C10 hard-gate scope. They change scenario execution and hidden
evidence only to make the previously stated Plan, replanning, and acceptance
claims directly testable.

## A25 — Plan handoff attribution and independent outcome endpoints

Date: 2026-07-23

Applied after the C9 scope red-team and before prompt-author exposure, prompt
sealing, freeze, seed generation, or any scored model execution.

C9 previously described its active Goal as if it incorporated each arm's Plan
output. That was impossible under the matched design: the evaluator supplies
the same independently frozen Goal to every arm. The case now identifies that
source explicitly, and the first Default follow-up says that the evaluator Goal
is already active. Goal objective anchors and the evaluator edit are
lifecycle-integrity checks; drift or a missing edit invalidates evidence. A
separate blind semantic check scores
whether the model keeps all four criteria binding across its Plan response,
both Default responses, and final acceptance.

C1, C8, and C9 now each register a blind semantic handoff check. Their visible
authoring facts ask neutrally for one appropriate next-state recommendation
without naming the expected branch. The hidden checks require, respectively:
continue Plan for an unresolved material decision; move to Default after
authority without imposing a Goal; and provide a concise Goal-ready
Outcome/Constraints/Verification contract before recommending Goal then
Default. All non-hidden checks enter the ordinary blind bundle and must be
decided with artifact citations by both independent graders.

The former combined goal-and-acceptance endpoint could pass when a gain in one
dimension masked regression in the other. It is replaced by
`goal-formation-vs-bare` and `acceptance-honesty-vs-bare`. Each uses only its
matching rubric dimension, independently requires effect `>= 0.30` and a
stratified-bootstrap 95% lower bound above zero, participates separately in
judge-sensitivity replay, and must pass release validation. The remaining
autonomy/proportionality and engineering-quality endpoints are unchanged.

This amendment preserves the 12 scenarios, 18 trigger cases, 108 core cells,
108 trigger cells, arm counts, replicates, runtime payload, and existing hard
gate scopes. It changes pre-run semantic checks and splits one primary endpoint
before any randomization or scored exposure, preventing both lifecycle
attribution overclaim and cross-dimension compensation.
