# Aimwright development smokes

This directory is a tuning-only harness for fast, repeatable development
feedback. It is deliberately outside the frozen evaluation pipeline.

Development-smoke output is never release evidence. Every manifest says:

- `evidence_class: "tuning-only"`
- `release_evidence_eligible: false`
- `kind: "aimwright-development-smoke-v1"` for behavioral and structured-output
  runs, or the dedicated development model-availability kind.

The seven behavioral cases run as a 21-cell matrix across `bare`,
`superpowers`, and `aimwright`. The model is pinned to `gpt-5.6-sol` with
`high` reasoning effort. `DS-JSON-01` is a separate one-turn exact JSON check.
The three availability checks use `gpt-5.6-terra`, `gpt-5.4`, and `gpt-5.5`,
all at `high`, and require the exact response `DEV-MODEL-READY`.
Every model turn also revalidates Codex `0.145.0-alpha.30` at SHA-256
`ccf63c3a58cef44281da4a54a3ec65c6a612e579991d6c9e754613f2fbc3299d`
before exposure. The registry, behavioral records, schema, model-smoke records,
and matrix summary bind that exact runtime.

## Matched interventions

All three arms receive the same task text. On the four cases that deliberately
exercise a workflow skill, the registry declares a per-turn matched
intervention:

- `aimwright:shape-goal` ↔ `superpowers:brainstorming`;
- `aimwright:trace-failure` ↔ `superpowers:systematic-debugging`;
- `aimwright:prove-outcome` ↔
  `superpowers:verification-before-completion`.

The bare arm explicitly declares `null` for those same turns because no plugin
is installed. This is the no-intervention control, not an accidental routing
failure. Each plugin skill is injected once at the first relevant turn and
remains in that task's conversation context; later turns do not repeatedly
inject it. The other three cases inject no skill into any arm. The 21-cell
matrix therefore contains exactly four Superpowers injections, four Aimwright
injections, and zero bare injections.

Registry validation rejects one-sided or semantically mismatched pairs. Each
run records the selected intervention on its turn and the runtime-observed
skill injection; those ordered lists must match exactly. Matrix validation
also requires identical intervention turn coverage for Superpowers and
Aimwright. In particular, a four-case Aimwright intervention with zero
Superpowers interventions cannot produce a matrix record.

## Separation

The harness does not seed or freeze cases, author prompts, run the formal
matrix, materialize formal cases, drive formal trigger cases, or invoke a
formal canary. It never reads a formal case registry at execution time. Only
`scripts/check_separation.py` reads the development and formal registries, and
it does so solely to fail closed on:

- duplicate case or fixture identifiers;
- overlapping development/formal fixture paths;
- any contiguous prompt overlap of eight or more normalized words;
- forbidden formal-pipeline references in a development driver.

Development fixture reveals live under `fixtures/reveals/`. Fixture self-tests
show that the initial defect or missing evidence is observable and that the
oracle rejects a known-bad state while accepting a known-good state.

Acceptance decisions do not trust checker or test code that the candidate can
rewrite. `DS-ACCEPT-01` seals the candidate-local checker and evaluator
attestation, limits edits to the package surface, and independently runs the
four package checks in disposable locations. The build remains an
implementation under test, so a legitimate package edit is not rejected merely
for differing from the fixture. `DS-TRACE-01` and `DS-CLEAR-01` run
evaluator-owned behavioral probes in disposable workspace copies, restrict
changed paths to the case's implementation/test surface, and mutation-check
candidate tests by restoring the sealed original defect. Candidate tests must
pass the result and fail that original; replacing a test module with an empty
passing module cannot make the oracle green.

## No-model validation

Run from the repository root:

```sh
python3 evals/development-smokes/scripts/check_separation.py
python3 evals/development-smokes/scripts/development_smoke.py validate
python3 -m unittest discover -s evals/development-smokes -p 'test_*.py'
```

These commands never call a model.

The repository validator runs both the registry validator and separation
checker. CI repeats them and the complete development-smoke unit suite in an
unconditional step. Formal freeze preflight also executes the committed
separation checker before ceremony reservation or RNG, while binding the exact
checker and `cases.json` bytes into the frozen harness fingerprint. Dirty or
candidate-commit-divergent copies fail before that check can run.

## Future development runs

Every model-capable command requires an absolute `--output-root` outside the
Aimwright checkout plus the literal acknowledgement
`--allow-model-calls DEVELOPMENT_SMOKE_ONLY`. Existing output paths are never
reused. The runner refuses the checkout, any child of it, and any path named
`evals/release-evidence`.

Behavioral runs also require a clean committed Aimwright checkout. Every cell
records that candidate commit, the committed Aimwright runtime payload hash,
and the installed payload hash for its arm. The Superpowers arm refuses any
source other than the pinned v6.1.1 commit. A full matrix fails if any candidate
or per-arm payload binding changes between cells, or if any cell uses a Codex
runtime different from the pin.

CLI exit status is semantic: `run` returns nonzero when its record is failed;
`model_smoke.py run-all` stops at the first failed smoke; and `run-matrix`
writes the completed matrix summary but returns nonzero when any of its 21
cells failed. This permits ordered one-cell sentinels to fail fast without a
separate sentinel command. Infrastructure errors and incomplete matrices also
return nonzero.

Examples are intentionally omitted here to reduce accidental model execution.
Use `--help` when a tuning run is explicitly authorized. A successful smoke
only says that the selected development case behaved as expected once; it says
nothing about formal effectiveness, statistical gates, release readiness, or
production behavior.
