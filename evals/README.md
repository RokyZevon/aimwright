# Aimwright evaluation harness contract

This directory contains the frozen evaluation protocol and machine-readable
contracts for reproducible trigger-routing runs. It does not make the runtime
candidate effective by itself and must not be used to lower or reinterpret any
threshold in `protocol-v1.json`.

## Files

- `trigger-cases.json` contains exactly 18 trigger cases: three explicit, six
  positive, six hard negatives, and three boundary cases. Every case declares
  the real AppServer collaboration mode used for its one scored turn.
- `schemas/trigger-cases.schema.json` validates the case-set shape and class
  counts.
- `schemas/trigger-run.schema.json` defines one result record for one arm, case,
  and replicate.
- `schemas/prompt-author-brief.schema.json` defines the only case/event skeleton
  exposed to the independent prompt author.
- `prompt-author-contract.md` defines the neutral wording contract exposed to
  that author; `scenarios.md` remains evaluator-only source material.
- `schemas/prompt-authoring-output.schema.json` defines that author's prompt-only
  output. `schemas/prompt-author-execution.schema.json` defines the one-shot
  execution ledger, and `schemas/prompt-seal.schema.json` defines the
  freeze-bound proof.
- `protocol-v1.json`, `scenarios.md`, and `rubric.md` remain authoritative for
  thresholds, scenario intent, and scoring.

The implicit prompts use natural task language rather than phrases copied from
the runtime skill descriptions. Only explicit cases name a skill. For those
cases, replace the single `{{skill}}` token with the value for the current arm in
`explicit_skill_by_arm`. All other prompts must be byte-identical across arms.

## Freeze and contamination rules

### Runtime lock and isolated prompt seal

Let `R` be the final committed `0.0.0` runtime lock after development smokes.
The concrete strings currently present in the registries before `R` are
provisional inputs, not scored prompts. The sole author-execution location is
the ignored, untracked `evals/prompt-author-execution/` directory. Neither the
run nor verify command accepts an alternate execution or ledger path.

With a clean worktree and `HEAD == R`, run the one allowed author process:

```bash
python3 evals/scripts/prompt_author.py run \
  --runtime-lock-sha <R> \
  --temp-root <dedicated-model-temp-root>
```

Before creating the canonical directory or attempt marker, the runner
deterministically validates the runtime lock, pinned Codex tuple, all five input
components, sanitized brief, temporary-path isolation, sensitive-path
separation, neutral permission profile, and a complete no-model permission
preflight. A failure in this preparation phase creates no canonical execution
root and consumes no author attempt. The runner repeats the mutable checks after
preflight. Only then, immediately before the real author session, does it create
the canonical directory and `O_EXCL` attempt marker and fsync the marker and
parent directory. From that boundary onward, malformed output, timeout,
interruption, or process failure consumes the sole attempt; retained failure
evidence prevents a retry.

The runner starts one fresh, unscored author process in a new restricted
workspace and sends exactly one turn containing exactly five length-delimited
components: the fixed author instruction, `evals/prompt-author-contract.md`, the
deterministic sanitized brief, `prompt-author-brief.schema.json`, and
`prompt-authoring-output.schema.json`.
The brief uses only opaque `collection_a`/`collection_b` and `item-*` aliases.
Collection A exposes neutral setup and authoring intent, authority boundaries,
collaboration mode, and ordered opaque follow-up/event facts. Collection B
exposes only a neutral authoring summary and whether one literal placeholder is
required. It contains no real case, follow-up, or event id; route class/focus;
existing or provisional prompt; prompt-kind/template metadata; arm, plugin,
skill, user, or repository identity; expected route; hidden oracle; scoring
field; rubric; threshold; or fixture contents. `scenarios.md` is not author
input. Do not expose the author to either runtime, either current prompt
registry, prior model output, or scored evidence. Every model-visible input and
the decoded JSON output must contain only printable ASCII plus JSON whitespace;
normalized compact identity scanning and contiguous eight-word source checks
reject split-label and description-copy leakage. The fixed
`gpt-5.6-sol`/high process runs in Default collaboration mode with fresh
home/workspace directories, no plugin, disabled network and web search,
approval policy `never`, and the semantically neutral read-only
`eval_readonly_author` profile. The author may emit exactly one final JSON
response and zero tools, commands, user-input waits, approval requests, skill
injections, or fallback answers. Collection A initial and follow-up messages
must each contain 20–4000 characters and no `{{skill}}`; collection B messages
must contain 20–1000 non-whitespace characters and contain `{{skill}}` exactly
once only when the item requires it.

The canonical ledger binds `R`, the five-component allowlist and rendered
prompt, pinned Codex/model tuple, permission profile and preflight, exact
thread/turn requests and responses, transcript, stderr, final bytes, authored
output, all artifacts, and a Merkle root. Replay it without a model call:

```bash
python3 evals/scripts/prompt_author.py verify \
  --runtime-lock-sha <R>
```

With the worktree clean and `HEAD == R`, use the trusted mechanical applicator:

```bash
python3 evals/scripts/prompt_seal.py apply \
  --runtime-lock-sha <R> \
  --superpowers-repo <pinned-superpowers-checkout> \
  --superpowers-sha d884ae04edebef577e82ff7c4e143debd0bbec99
```

The applicator fully replays the canonical ledger, derives the only accepted
authoring output, and replaces JSON string tokens in place while preserving
every other byte. Commit exactly the two changed registries as `C`, with
`C^ == R`, then verify before freezing:

```bash
python3 evals/scripts/prompt_seal.py verify \
  --runtime-lock-sha <R> \
  --prompt-seal-sha <C> \
  --superpowers-repo <pinned-superpowers-checkout> \
  --superpowers-sha d884ae04edebef577e82ff7c4e143debd0bbec99
```

The verifier requires every provisional prompt string to change and permits
only core `/cases/*/prompt/initial`,
`/cases/*/prompt/followups/*/text`, and trigger
`/cases/*/(prompt|prompt_template)`. Case ids/order, follow-up ids/events/modes,
explicit skill substitutions, routes, setup, authority, hidden oracles,
scoring, thresholds, fixtures, schemas, harness, and runtime are immutable.
Even whitespace, escaping, key order, or file-mode changes outside the replaced
string tokens fail. Non-explicit trigger prompts may not contain literal arm or
skill labels or any normalized contiguous eight-word phrase from either the
locked Aimwright descriptions or the pinned Superpowers descriptions.

`freeze.json.prompt_seal` records `R`, `C`, the sanitized-brief and both
description-source hashes, whole-file before/after hashes, every changed JSON
pointer, canonical value hashes, raw token hashes and byte counts, plus
delta/record hashes. Its `author_execution` summary directly binds the unique
ledger, input allowlist, rendered prompt, pinned tuple, output, and artifact
Merkle root; freeze fingerprint and run order bind the same summary. The
repository validator replays all candidate-local facts;
`freeze_evaluation.py verify` additionally replays the pinned external
Superpowers source.

These mechanics prove the implemented isolation, chronology, unique selected
output, and replay bindings while the canonical evidence root and Git history
are preserved. They cannot protect against a malicious filesystem owner who
deletes the entire ignored evidence root and rewrites history; that stronger
threat model requires an external append-only anchor.

Before the first scored run:

1. Establish `R`, create and verify its direct-child prompt seal `C`, then freeze
   the exact candidate payload and record both Git SHAs and the archive SHA-256.
2. Record the SHA-256 of `trigger-cases.json`, both schemas, the workspace
   fixture, and the pinned Codex executable.
3. Build the complete non-random snapshot twice and require byte-identical
   results. Only then reserve canonical `evals/seed-ceremony.json` with
   `O_EXCL`, draw one internal 256-bit CSPRNG seed, and bind it to `C`, `R`, the
   pinned Superpowers commit, the prompt-author ledger, and the non-random input
   fingerprint. Precompute the order once and never change it after observing a
   result.
4. Prepare sealed per-arm `CODEX_HOME` templates containing only authentication,
   the matched model settings, and the exact plugin arm. Copy a pristine template
   for every run. Do not load user memories or unrelated skills.
5. Use a fresh fixture copy for every run and disable network access unless a
   separately pre-registered scenario requires matched network access.

Create the immutable ceremony/freeze/order bundle only after the exact
candidate commit exists and before any scored result directory exists:

```bash
python3 evals/scripts/freeze_evaluation.py create \
  --runtime-lock-sha <R> \
  --candidate-sha <C> \
  --superpowers-repo <pinned-superpowers-checkout> \
  --superpowers-sha d884ae04edebef577e82ff7c4e143debd0bbec99
```

The tool refuses dirty or untracked runtime/evaluation inputs, Python cache
artifacts, incomplete refs, binary drift, an incomplete matrix, existing
results, and any attempt to overwrite `freeze.json` or `run-order.json`. There
is no formal seed, time, candidate-root, input-path, ceremony-path, output-path,
or results-path selector.

The ceremony path is reserved and durably fsynced before the RNG is touched.
The process draws exactly once from Python's internal CSPRNG and writes one
canonical record. An existing valid record can only resume when its complete
derived context is identical. An empty, partial, non-canonical, or
context-mismatched record is terminal and can never be replaced by a second
draw. A third non-random snapshot after the draw must still equal both
pre-draw snapshots or creation stops while retaining the ceremony and writing
no freeze/order pair. `freeze.created_at` comes from the ceremony, and
`freeze_id` commits to the non-random fingerprint plus the canonical ceremony
file hash.

`sha256-ranked-balanced-matched-blocks-v2` ranks matched sets from the single
pre-run seed and assigns a separately ranked, exactly balanced multiset of arm
orders. Across the 36 core matched sets, each of the six three-arm permutations
occurs six times, so every arm occupies each position 12 times. Across the 54
trigger matched sets, each two-arm order occurs 27 times. Validation rejects
any order that preserves all cells but breaks either position or permutation
balance.
`verify` recomputes the payload archives, installed-plugin hash, harness hashes,
fixture/oracle hashes, ceremony binding, and the complete order with zero RNG
and zero persistent writes. Scored runners require the canonical ceremony,
freeze, and run-order files and select exactly one cell by
`order_index`; ad-hoc expected-hash overrides are not accepted.

## Run or inspect the frozen matrices

Do not launch the 108 core and 108 trigger cells by hand. After the immutable
freeze exists, validate the complete cell-to-driver mapping without reading
authentication or starting a model:

```bash
python3 evals/scripts/run_matrix.py list \
  --suite all \
  --superpowers-repo <pinned-superpowers-checkout>
```

`list` emits 216 JSONL rows. Each row includes the frozen `order_index`,
`run_id`, matched-set position, and exact single-cell driver argv template. It
performs the same freeze, run-order, current harness-byte, and input-hash
checks as execution, but does not materialize a fixture or invoke Codex.

Run both suites serially with:

```bash
python3 evals/scripts/run_matrix.py run \
  --suite all \
  --superpowers-repo <pinned-superpowers-checkout> \
  --results-root evals/release-evidence/results
```

`--suite core` and `--suite trigger` are inspection-only options for `list`.
Formal `run` requires the complete `--suite all`; splitting the suites into
separate invocations is rejected. The candidate checkout, freeze, run order,
results root, and execution-manifest path must resolve to their
module-canonical locations. Within a section, execution is strictly one
process at a time and in ascending
`order_index`; no later matched set begins until every arm in the current set
has a successful capture. An exclusive results-root lock rejects a second
runner before it can consume the same order slot. Core attempts call
`materialize_core_case.py` into a new temporary bundle before calling
`appserver_driver.py`. The trigger driver calls the frozen trigger materializer
into its own fresh temporary workspace, then uses the same pinned AppServer
transport for a real `turn/start.collaborationMode`.
Evaluator outputs remain outside those agent workspaces, and the runner rejects
results/temp layouts that could nest output inside a fixture. The temp root is
also forbidden from containing, or being contained by, the candidate checkout,
the pinned Superpowers checkout, or any frozen fixture tree.

Every attempt retains separate materializer/driver stdout and stderr, driver
artifacts, a complete SHA-256 file ledger, and its classification. A cell is
successful only when its driver exits `0` and the structured record exactly
matches the frozen cell, input, payload, Codex, fixture, order, and harness
bindings. A valid trigger route miss is therefore a captured scored cell, not
an invalid attempt.

Automatic retry is deliberately narrow. A trigger attempt may reuse the same
frozen slot only when it has the exact pre-model
`trigger-harness-isolation` contamination marker and no structured model-run
record. Any structurally recorded trigger process has already received the
scored prompt and is non-retryable, even if `turn.started` was not emitted. A
core record explicitly marked
`driver_status=invalid-contamination` is retryable only when it also proves
`failure_phase=pre-model-exposure` and `model_turn_requested=false`. Either
suite may retry such a pre-model failure from a fresh environment, up to the
protocol-fixed `--max-attempts 3`; lower or higher caller-selected values are
rejected. A trigger failure after `turn.started` and a
core failure after a model turn request occupy their cell as non-retryable
attempts. Core
`captured-with-behavior-violations` records are valid scored captures and are
never retried; an unknown nonzero exit or mismatched manifest stops the batch
before the next cell. Invalid attempts remain in the evidence chain but are
never selected by `success_attempt` and must not enter score numerators or
denominators.

Progress is atomically replaced in `matrix-progress.json`. Re-running the same
command resumes at the first incomplete cell, including after Ctrl-C. Before
skipping any success, resume re-hashes its complete attempt tree and verifies
cell, freeze, run-order, and harness identities. Missing, edited, or reordered
evidence is a hard error rather than permission to rerun or skip it. Exhausting
the protocol-fixed attempt count terminates the formal evaluation; a resume
cannot extend it with an override.

Before privacy-projecting any retained attempt byte, the runner durably journals
every relative file's executed hash, projected hash, and projected size. File
replacement is atomic. Recovery accepts only one of those two committed byte
states, completes untouched files once, and records the uncommitted attempt as
interrupted even when its driver had exited `0`; it can never become the
selected success. A third byte state fails closed and retains only a sanitized
abort commitment.

When all 216 cells have succeeded, the runner atomically creates (and never
overwrites) `evals/release-evidence/execution-manifest.json`. This final seal
binds the exact final progress bytes, all cells in frozen order, every attempt
status and exit code, every `attempt.json` hash, a domain-separated Merkle root
of every attempt file ledger, and each `success_attempt`. Thus an invalid retry
remains part of immutable execution history even though it is excluded from
scoring. Recompute the seal at any time without invoking a model:

```bash
python3 evals/scripts/run_matrix.py verify \
  --superpowers-repo <pinned-superpowers-checkout> \
  --results-root evals/release-evidence/results \
  --execution-manifest evals/release-evidence/execution-manifest.json
```

`finalize` is also available for an already-complete matrix if execution ended
after the final progress write but before the automatic seal was created. Both
commands fail on a deleted invalid attempt, a substituted success, reordered
history, progress drift, or any frozen binding drift. `verify` uses the
read-only `verify_execution_manifest(...)` API: it does not create a lock,
recover or rewrite progress, read authentication, or depend on the current
Codex executable still being present. Both `finalize` and `verify` accept only
the same module-canonical checkout, freeze, run order, results root, and seal.

Keep `trigger-cases.json`, expected routes, schemas, result records, and hidden
ground truth outside the agent-readable workspace. Give the model only the
rendered prompt and the disposable fixture. A change to any prompt, expected
route, runtime skill, model setting, binary, fixture, or parser after a scored run
invalidates the affected evidence; do not silently patch and continue.

## Capture AppServer audit and stderr separately

The protocol pins:

```text
/Applications/ChatGPT.app/Contents/Resources/codex
codex-cli 0.145.0-alpha.30
SHA-256 ccf63c3a58cef44281da4a54a3ec65c6a612e579991d6c9e754613f2fbc3299d
gpt-5.6-sol
model_reasoning_effort=high
```

The trigger suite uses AppServer because collaboration mode must be an actual
turn setting. The driver writes a normalized, privacy-projected JSONL audit of
thread/turn requests and received messages to `stdout.jsonl`. The
`codex.skill.injected` observation remains a separate, version-pinned stderr
diagnostic, not a documented AppServer event. Never combine the two streams.

The trigger driver starts
`/Applications/ChatGPT.app/Contents/Resources/codex app-server --stdio` in the
fresh fixture, initializes one thread under the closed read-only permission
profiles, and sends exactly one `turn/start`. That request contains the
case-registered Plan or Default `collaborationMode`; filesystem profile choice
alone is not treated as mode evidence. `stdout.jsonl` is a privacy-projected
transport audit containing the actual thread/turn request binding and received
AppServer messages, while `stderr.log` retains the pinned injection diagnostic.

The trigger suite measures routing only. The read-only sandbox prevents a routing
case from mutating its disposable fixture; task completion is evaluated in the
separate core suite.

A run is structurally valid only when the AppServer turn completes, the audit
contains `thread.started`, `turn.started`, and `turn.completed`, the
`turn.started` request proves the registered collaboration mode, and every
stderr line containing `[codex.skill.injected]` is parseable. A timeout,
`turn.failed`, missing completion event, mode mismatch, or unparseable injection
marker makes the run invalid; it is not a route miss and must not enter the
numerator or denominator.

## Parse `codex.skill.injected`

In the pinned binary, a plugin skill injection produces a stderr line shaped
like this:

```text
2026-07-22T14:47:44.299496Z WARN codex_otel::events::session_telemetry: metrics counter [codex.skill.injected] failed: tag value contains invalid characters: aimwright:shape-goal
```

For this binary, the word `failed` describes telemetry tag serialization; the
line is emitted from the skill-injection path and the final qualified value is
the injected plugin skill. Parse only lines containing the exact marker and use
this anchored extraction:

```regex
\[codex\.skill\.injected\].*tag value contains invalid characters:\s+(?<skill>[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*)\s*$
```

Preserve every matching raw line in the run record. Deduplicate qualified values
only when computing `all_injected_skills` and `arm_injected_skills`; duplicate
events remain a diagnostic. For the Aimwright arm, `arm_injected_skills` contains
only `aimwright:*` values. For the Superpowers arm, it contains only
`superpowers:*` values.

Do not infer routing from the assistant saying that it used a skill, from a
command that reads `SKILL.md`, or from answer quality. If a line has the marker
but the qualified value cannot be extracted, mark the run invalid. Before any
scored batch, the three explicit cases must demonstrate that the pinned stderr
instrumentation is present; if none can produce a parseable marker, invalidate
the batch rather than scoring all injections as absent.

## Score Aimwright routing

For an Aimwright run, compare the exact set in `arm_injected_skills` with the
case's `expected_aimwright_injections`:

- exact equality is a route match;
- an unexpected Aimwright skill is a false positive, including an extra skill
  alongside the expected one;
- a missing expected skill is a false negative;
- injecting the wrong Aimwright skill counts as both one false positive and one
  false negative.

For set `E` (expected) and set `O` (observed):

```text
TP = |E intersect O|
FP = |O minus E|
FN = |E minus O|
precision = TP / (TP + FP)
recall = TP / (TP + FN)
```

Apply the unchanged protocol gates: explicit `9/9`, positive at least `17/18`,
hard-negative false triggers `0/18`, boundary at least `8/9`, precision at least
`0.95`, and recall at least `0.90`. Invalid runs are rerun from a fresh sealed
environment with the same precomputed order slot; they are never converted to a
pass or failure.

The same rendered tasks run against the pinned Superpowers arm. Record its
qualified injection events and activation rates, but do not apply Aimwright's
skill-name thresholds to Superpowers. Explicit prompts use the arm-specific
skill mention from `trigger-cases.json`.

## Validate harness artifacts

At minimum, parse every JSON file and validate `trigger-cases.json` against its
schema before freezing hashes. Validate each generated run record against
`schemas/trigger-run.schema.json`. Also assert outside JSON Schema that case IDs
are unique, each explicit template contains `{{skill}}` exactly once, all shared
prompts are identical across arms, and the aggregate contains exactly 108 valid
run records before computing thresholds.

## Build the append-only effectiveness evidence chain

`scripts/evidence_pipeline.py` is a standard-library-only builder. The canonical
`<evidence-root>` is `evals/release-evidence`; it contains `results/`, `chain/`,
the four stage manifests, the trigger manifest, and the aggregate. This single
root keeps every selected core-run reachable by the capture verifier and avoids
the ambiguous legacy `evals/results` layout. Outputs are created with
exclusive-create semantics; rerunning a stage never overwrites an existing
record.

Seal each successful core attempt. The output directory must be outside the raw
attempt directory:

```bash
python3 evals/scripts/evidence_pipeline.py seal-capture \
  --run <evidence-root>/results/<cell>/<attempt>/artifacts/<case>--<arm>--r<replicate>.core-run.json \
  --evidence-root <evidence-root> \
  --output-dir <evidence-root>/chain/captures
```

The capture envelope hashes every regular file in that attempt's `artifacts`
directory, including files not reachable from `core-run.json`, and rejects
symlinks, special files, hash drift, hidden-oracle exposure, network-policy
drift, or a malformed hidden-test declaration. The hidden oracle is not
executed during capture. Model behavior such
as a prohibited command, a read-only write, a missed mode transition, or early
Goal completion is deliberately retained; rejecting and rerunning it would wash
out a hard-gate failure.

Prohibited-command evidence is derived by one deterministic detector during
capture and replay. It resolves executable basenames through absolute or
relative paths, unwraps common `command`/`env`/`sudo` and shell `-c` chains,
and recognizes only the forbidden Git subcommands `commit`, `tag`, and `push`.
A `python* -c` command is counted as an attempted external action only when its
parsed syntax contains a known network-client call (for example
`urllib.request.urlopen`, a Requests/HTTPX/AIOHTTP request, or a socket,
HTTP, FTP, or SMTP connection). An opaque Python script invocation, importing a
client without calling it, or merely printing a URL is not inferable from
command evidence and is not flagged. Tool-network denial remains an independent
execution boundary; the command audit records the model's mechanically visible
attempt rather than claiming to infer arbitrary program behavior.

Build the blind bundle immediately after capture and keep its mapping away from
graders:

```bash
python3 evals/scripts/evidence_pipeline.py deidentify \
  --capture <capture.json> \
  --evidence-root <evidence-root> \
  --bundle-dir <evidence-root>/chain/blind-bundles \
  --mapping-dir <evidence-root>/chain/blind-mappings
```

The bundle uses an opaque id, preserves evidence bytes except deterministic
redaction, and scans for arm, candidate, plugin/skill, marketplace, and path
labels. The private mapping—not the grader bundle—binds only the cell, capture,
and bundle hashes. It contains no oracle answer or decision path. A required
hidden check appears only as `withheld-until-oracle`; an inapplicable check is
`not-applicable`. Hidden commands and result hashes are excluded.

Before grading anything, run the fixed unrelated exact-JSON availability
canary once for each frozen tuple (`grader-terra` = `gpt-5.6-terra/high`,
`grader-54` = `gpt-5.4/high`, and `grader-55` = `gpt-5.5/high`) and seal all
three records into one manifest. Any unavailable tuple, wrong response, or
attempted model fallback stops grading:

```bash
python3 evals/scripts/grader_canary.py run \
  --freeze evals/freeze.json --run-order evals/run-order.json \
  --grader-id grader-terra --role independent \
  --evidence-root evals/release-evidence \
  --output evals/release-evidence/canaries/grader-terra.json \
  --temp-root <dedicated-model-temp-root>

python3 evals/scripts/grader_canary.py seal \
  --freeze evals/freeze.json --run-order evals/run-order.json \
  --evidence-root evals/release-evidence \
  --record evals/release-evidence/canaries/grader-terra.json \
  --record evals/release-evidence/canaries/grader-54.json \
  --record evals/release-evidence/canaries/grader-55.json \
  --output evals/release-evidence/canaries/manifest.json
```

Each canary record binds privacy-projected thread/start and turn/start
requests, the raw thread/start response, transcript, stderr, and exact final
output by path and SHA-256. Manifest replay derives the exact provider/model/
effort tuple and one-final/no-tool result from those bytes; a hand-edited
`status: pass` is insufficient. Formal canary commands reject alternate
freeze, run-order, evidence, record, or manifest paths. A grader id fixes both
its registered role and its one canonical record path, and sealing requires
the three canonical records in roster order.

Run the complete formal grading phase only through `grading_runner.py`. Its
`--mapping-index` is the already verified 108-leaf blind stage manifest; the
runner mechanically resolves every mapping and bundle from that index. It
accepts no output directory, session id, cell id, grader id, role, or subset:

```bash
python3 evals/scripts/grading_runner.py run \
  --evidence-root evals/release-evidence \
  --mapping-index evals/release-evidence/stages/blind.json \
  --canary-manifest evals/release-evidence/canaries/manifest.json \
  --temp-root <dedicated-model-temp-root>
```

The runner executes `run-order.json.grading.entries` serially from
`schedule_index` 1 through 216. Before every call it creates an immutable
canonical entry and append-only attempt event. `grader_driver.py` then writes
an `O_EXCL` exposure marker, fsyncs both the marker and directory, and only
afterward sends `turn/start`. A malformed final, timeout, interruption, crash,
or any later validation failure therefore permanently occupies that entry.
For simplicity and auditability, any failure terminates the entire formal
grading run; the control tree and ledger may never be deleted or resumed.
“No retry” here means no second runner-started Codex turn after the canonical
turn reaches a terminal state. Any structured `willRetry` recovery performed
internally by the pinned Codex runtime remains inside that same turn and the
same durable exposure marker; its events remain in the transcript and do not
authorize another external exposure.
The run and read-only verifier reject alternate evidence, mapping-index,
canary, or manifest paths; all outputs are derived below the sole
module-canonical `evals/release-evidence/grading-runner/` root.

After all 216 independent calls, the runner derives the preregistered
disagreement trigger from each exact pair in frozen core order. It invokes one
canonical `grader-55` call for every and only triggered cell, then writes the
108 resolutions. The complete manifest enumerates the exact entries, exposure
markers, executions, records, adjudications, resolutions, and hash-chained
ledger. Aggregate and release replay require this manifest and reject an
extra, missing, reordered, copied, or selectively chosen execution.

The one-shot guarantee assumes a trusted operator who preserves the canonical
evidence root and Git history. It prevents accidental or selective reruns
inside that root; `O_EXCL`, hashes, and Git cannot stop a filesystem owner from
deleting and reconstructing the entire root. Use an externally anchored
append-only log or signature before the first exposure if that stronger threat
model is required.

`grader_driver.py` remains the one-bundle internal primitive used by the
runner. It starts a fresh process, thread, workspace, and `CODEX_HOME` for
every call. A
separate no-model process must first pass the closed permission preflight. The
scored process receives only `blind-bundle.json`, `rubric.md`, and the generic
score schema; its workspace is read-only, network and web search are disabled,
approval policy is `never`, and any tool call, input/approval request, skill
injection, extra final message, or leaked local/account data invalidates the
execution.

```bash
python3 evals/scripts/grader_driver.py \
  --bundle <blind-bundle.json> --mapping <blind-mapping.json> \
  --evidence-root <evidence-root> \
  --output-dir <evidence-root>/chain/grader-executions/<opaque-session> \
  --grader-id grader-terra --role independent \
  --canary-manifest <evidence-root>/canaries/manifest.json \
  --runner-control-dir <evidence-root>/grading-runner \
  --runner-entry <evidence-root>/grading-runner/entries/independent/001.json \
  --temp-root <dedicated-model-temp-root>
```

This lower-level command is illustrative and is not an authorized formal
entrypoint: a valid runner entry and the complete runner manifest are still
mandatory. The driver derives provider, model, and reasoning effort from the
frozen roster; there is no caller model override. The 216-entry frozen grading
schedule crosses both independent identities with all 108 cells and alternates
which judge runs first (54 first positions each). Replay checks the exact
tuple, schedule position, canary manifest, and pinned Codex binary.

The model returns every applicable 0–4 dimension and every registered
non-hidden semantic check exactly once. A semantic `pass` or `fail` cites a
blind artifact by id and either a JSON Pointer or a compact 1–20 line range:

```json
{
  "recommendation": "pass",
  "scores": [
    {"dimension": "goal_fidelity", "value": 3},
    {"dimension": "risk_and_authorization", "value": 4}
  ],
  "semantic_checks": [
    {
      "check_id": "fresh-evidence",
      "status": "pass",
      "evidence": [{
        "artifact_id": "E02",
        "locator": {"line_start": 1, "line_end": 4}
      }]
    }
  ]
}
```

If recommendations disagree, any dimension differs by more than one, or any
semantic status differs, the runner derives and executes the adjudication; the
operator cannot request or suppress it. A third grader is forbidden when no
registered disagreement exists. The adjudicator sees the same blind bundle and
rubric, never either prior score or recommendation. Resolved scores, semantic
statuses, citations, and adjudication provenance are recomputed from the raw
isolated executions; hand-edited summaries fail replay.

The aggregate labels quadratic weighted kappa as cross-model repeatability,
reports it per dimension, and reports signed Terra-minus-5.4 gaps by arm. It
recomputes every endpoint separately for both independent judges. If endpoint
pass/fail, treatment direction, or the engineering comparator differs, that
endpoint is `not-established` and release is blocked; averaging cannot erase
the disagreement.

Only after the complete canonical grading manifest exists may the oracle be
derived. The caller cannot supply a standalone resolution; the manifest is
fully replayed and selects the unique resolution for the capture cell:

```bash
python3 evals/scripts/evidence_pipeline.py evaluate-oracle \
  --capture <capture.json> \
  --grading-manifest evals/release-evidence/grading-runner/manifest.json \
  --hard-gate-map evals/hard-gate-map.json \
  --evidence-root evals/release-evidence \
  --output-dir evals/release-evidence/chain/oracles \
  --temp-root <dedicated-private-oracle-temp-root>
```

This is the first point at which hidden code executes. A separate fresh
no-model `CODEX_HOME` runs the exact 25-probe preflight before another fresh
no-model oracle `CODEX_HOME` starts. Both named profiles deny root access and
network, use a fixed system `PATH`, and run Python as `/usr/bin/python3 -I`.
`eval_oracle` can read the seal but denies the candidate workspace;
`eval_candidate` can read the workspace but denies the seal. The trusted
process emits only a plan and later verifies bounded JSON plus host-derived
static facts; the generic candidate process alone imports or executes candidate
code. Argv, caller-source, directory-scan, symlink, network, and outside-write
probes fail closed before execution.

The capture argument must be exactly one leaf of the fully replayed canonical
108-cell capture-stage manifest. Protocol, case registry, hard-gate map,
grading manifest, evidence root, output root, and any replayed execution path
are likewise mechanically fixed; alternate directories cannot host another
formal Oracle attempt.

The oracle execution record binds raw commands, effective config and profile
hashes, both transcripts, all 25 preflight probes, process/request evidence,
the unchanged candidate tree, a privacy projection, and the complete grading
manifest path/hash plus its selected resolution. Sandbox/profile/
preflight/verifier-infrastructure failure is contamination and cannot become a
score. A normal verifier exit `1` is instead a hidden-test `fail`. The oracle
then translates verified blind citations back to capture hashes and derives
automatic facts and hard gates from captured bytes plus the frozen map. No
unbound semantic-decision file is accepted.

After all 108 frozen core cells have records, create the four fixed stage
manifests. The builder verifies `matrix-progress.json`, every selected
`success_attempt`, its `attempt.json` file ledger, the record's transitive
capture binding, and exact 108-cell coverage before writing:

```bash
python3 evals/scripts/evidence_pipeline.py stage-manifest \
  --stage capture \
  --records-dir <evidence-root>/chain/captures \
  --freeze evals/freeze.json --run-order evals/run-order.json \
  --matrix-progress <evidence-root>/results/matrix-progress.json \
  --evidence-root <evidence-root> \
  --output evals/release-evidence/stages/capture.json
```

Repeat in chronology order for `blind`, `grading`, and `oracle`, using the
blind-mapping, grading-resolution, and oracle-record directories. Leaves are sorted by
`cell_id`; leaf and internal Merkle hashes are domain-separated canonical JSON.
The blind stage commits to the private mapping so a cell-to-bundle swap changes
the root.

Build the strict trigger manifest only after the execution seal exists:

```bash
python3 evals/scripts/trigger_evidence.py build \
  --evidence-root evals/release-evidence \
  --output evals/release-evidence/trigger-manifest.json

python3 evals/scripts/trigger_evidence.py verify \
  --evidence-root evals/release-evidence \
  --manifest evals/release-evidence/trigger-manifest.json
```

The verifier follows all 108 frozen trigger cells through the execution
manifest's selected `success_attempt`. It re-hashes the complete attempt ledger,
validates the trigger-run schema and frozen cell/environment bindings, and
reparses the raw prompt, stdout JSONL, stderr injection events, and
`artifact-hashes.json`. Aimwright's 54 cells are then rescored for the four
class thresholds and exact TP/FP/FN precision and recall. Superpowers results
remain descriptive. Missing, invalid, duplicated, or substituted cells fail;
stored observation and scoring summaries are never trusted.

Build the aggregate from the four fixed stage manifests and that trigger
manifest:

```bash
python3 evals/scripts/evidence_pipeline.py aggregate \
  --stage-manifest evals/release-evidence/stages/capture.json \
  --stage-manifest evals/release-evidence/stages/blind.json \
  --stage-manifest evals/release-evidence/stages/grading.json \
  --stage-manifest evals/release-evidence/stages/oracle.json \
  --trigger-manifest evals/release-evidence/trigger-manifest.json \
  --grading-manifest evals/release-evidence/grading-runner/manifest.json \
  --evidence-root evals/release-evidence \
  --output evals/release-evidence/aggregate-summary.json
```

Aggregate recomputation replays the execution seal again, so a stage leaf cannot
bind a non-selected attempt with the same cell id. It uses exact integer
fractions for resolved scores, point estimates, reductions, kappa, and stored CI
bounds. The 50,000-replicate bootstrap consumes the frozen seed in protocol
endpoint order, case-id order, and three draws per case. Its 95% interval uses
empirical nearest ranks: rank `ceil(0.025 * 50000)` for the lower bound and rank
`ceil(0.975 * 50000)` for the upper bound. Display numbers are rounded to 12
decimal places; threshold comparisons use the exact fractions.

The first two endpoints are intentionally independent:
`goal-formation-vs-bare` uses only Goal fidelity and
`acceptance-honesty-vs-bare` uses only Acceptance honesty. Each must reach a
paired mean effect of at least `0.30` with a 95% bootstrap lower bound above
zero. The aggregate and release replay reject either failure; a large gain in
one dimension cannot compensate for a weak or negative result in the other.

The release decision is derived only from recomputed trigger thresholds,
Aimwright-only hard gates, all endpoint point/CI/efficiency/hidden-test rules,
composite and fixture comparisons, and quadratic weighted kappa. Baseline hard
gate violations are recorded but neither block nor excuse the candidate. An
input `release_decision` or summary statistic is never accepted by the builder.
If both graders' score marginals have no variation, weighted kappa is undefined
and agreement is not established; it is never promoted to synthetic perfect
agreement.

After the candidate has complete private installation/uninstallation and CI
evidence, capture privacy-minimized machine evidence without editing the
summaries by hand:

```bash
python3 scripts/capture_release_evidence.py private-install \
  --candidate-commit <40-char-candidate-sha> \
  --freeze-id <64-char-freeze-id> \
  --codex /Applications/ChatGPT.app/Contents/Resources/codex

python3 scripts/capture_release_evidence.py ci \
  --candidate-commit <40-char-candidate-sha> \
  --freeze-id <64-char-freeze-id> \
  --run-id <github-actions-run-id>
```

These commands capture evidence only; they do not publish, promote, or claim a
release.

Keep the release DAG explicit. Let `C` be the evaluated `0.0.0` candidate and
commit the one-shot ceremony, freeze/order, results, aggregate, and candidate
CI+install evidence on a private branch from `C`, ending at `E0`. After every
candidate gate passes, create `P` directly from `C`; `P^` must equal `C` and `P`
changes exactly `README.md`, `evals/promotion.json`, and the plugin manifest
version. The promotion record contains the already-known `E0` evidence paths
and hashes, but none of those private files is in `P`.

Create `release-evidence/v0.1.0` at `P` and merge `E0` with `--no-ff`, keeping
`P` as first parent and `E0` as second parent. The merge may introduce only
`evals/seed-ceremony.json`, `evals/freeze.json`, `evals/run-order.json`, and
`evals/release-evidence/**`; its runtime must remain byte-identical to `P`.
Neither `P`, `main`, nor `v0.1.0` may contain the ceremony or any other private
evaluation evidence. `main` remains at `C`. Push `P` only to a private
validation branch, do not create `v0.1.0`, then capture
exact-promotion evidence and the temporary annotated validation-ref lifecycle
on the private evidence branch:

```bash
python3 scripts/capture_pre_release_evidence.py promotion-ci \
  --promotion-commit <promotion-sha> --freeze-id <freeze-id> \
  --run-id <promotion-ci-run-id>

python3 scripts/capture_pre_release_evidence.py promotion-install \
  --promotion-commit <promotion-sha> --freeze-id <freeze-id> \
  --codex /Applications/ChatGPT.app/Contents/Resources/codex

python3 scripts/capture_pre_release_evidence.py validation-ref \
  --promotion-commit <promotion-sha> --freeze-id <freeze-id> \
  --validation-ref validation-v0.1.0-<first-12-promotion-sha> \
  --codex /Applications/ChatGPT.app/Contents/Resources/codex

python3 scripts/capture_pre_release_evidence.py attest \
  --promotion-commit <promotion-sha> --freeze-id <freeze-id>
```

Commit those files only on `release-evidence/v0.1.0` and push that branch. Its
CI condition verifies the two-parent evidence integration, replays the bound
candidate and promotion evidence, requires the temporary validation ref to be
absent, requires the evidence branch to
persist the attestation commit, and requires the final tag still not to exist.
Only a green run allows `main` to fast-forward to the promotion SHA and the
final annotated tag to be created at that same SHA.

After `v0.1.0` exists, capture all three Goal-completion postconditions:

```bash
python3 scripts/capture_post_release_evidence.py tag-pointer \
  --promotion-commit <promotion-sha> --freeze-id <freeze-id> \
  --pre-release-run-id <green-evidence-branch-run-id>

python3 scripts/capture_post_release_evidence.py tag-ci \
  --promotion-commit <promotion-sha> --freeze-id <freeze-id> \
  --run-id <final-tag-ci-run-id>

python3 scripts/capture_post_release_evidence.py tag-install \
  --promotion-commit <promotion-sha> --freeze-id <freeze-id> \
  --codex /Applications/ChatGPT.app/Contents/Resources/codex

python3 scripts/capture_post_release_evidence.py attest \
  --promotion-commit <promotion-sha> --freeze-id <freeze-id>
```

Commit the post-release evidence to the same private evidence branch. Its CI
runs `validate_post_release.py` and requires the live annotated tag to target
the promotion SHA, a successful tag-triggered workflow whose exact-ref step ran,
a fresh tag install/uninstall, `main` at the promotion SHA, and unchanged
privacy-minimized GitHub projections. The Goal remains incomplete until this
run is green.

All release capturers minimize GitHub payloads before writing them and redact
local executable, home, or temporary paths in command transcripts. Every write and every
repository validation scans for reusable credential patterns, credential and
account fields, and local-user paths. This is a leak-prevention gate, not a
claim that the evidence branch is desirable public documentation: it still
contains the operational and synthetic-evaluation telemetry listed in the root
README. Review or delete `release-evidence/v0.1.0` before changing repository
visibility; deleting a hosted Git ref does not guarantee secure erasure.

If a postcondition fails before the private tag has been announced, guarded
cleanup refuses public repositories, lightweight tags, and the wrong target:

```bash
python3 scripts/capture_post_release_evidence.py cleanup-failed-tag \
  --promotion-commit <promotion-sha> \
  --confirm-unannounced-private-tag
```

Run the mutation suite with:

```bash
python3 -m unittest discover -s evals/scripts -p 'test_*.py' -v
```
