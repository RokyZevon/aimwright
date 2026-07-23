# Aimwright

Aimwright is a lightweight Codex workflow plugin for GPT-5.6. It focuses on
three moments where extra discipline can improve an autonomous coding agent:
choosing the right outcome, tracing an observed failure, and proving that the
delivered state actually meets the goal.

It is intentionally not a replacement software-development lifecycle. Normal
implementation, replanning, testing depth, delegation, and tool choice remain
with Codex.

> Current repository status: unreleased `0.0.0` candidate. The first tag will be
> `v0.1.0` only after the pre-registered three-arm effectiveness, safety, CI, and
> private-installation gates pass, followed by private pre-release validation of
> the exact promotion commit. No final release tag exists during those gates.

## Skills

| Skill | Use it for | It deliberately avoids |
|---|---|---|
| `$shape-goal` | Ambiguous design, scoping, acceptance criteria, and Plan-to-execution handoff | Gating clear routine work or turning a plan into a fixed command |
| `$trace-failure` | Bugs, failing tests/builds, regressions, performance failures, and unexpected runtime behavior | Speculative debugging phases or modifying files during diagnosis-only work |
| `$prove-outcome` | Explicit acceptance, merge/release readiness, active Goal completion, and uncertain multi-criterion outcomes | Treating a green subset, push, or checklist as proof of the whole goal |

Skills can be invoked explicitly by name. Codex may also select them when the
request matches their narrow trigger descriptions.

## Plan, Default, and Goal

Aimwright follows Codex's native model:

- the UI's “Goal mode” is the outer outcome and completion contract for a task;
- Plan mode investigates, resolves material choices, and defines acceptance;
- Default mode implements, adapts the route to evidence, and verifies.

The goal is authoritative. The plan is a current execution hypothesis. If
repository reality invalidates the route without changing the outcome or
authorization boundary, Codex should replan and continue rather than obeying a
stale checklist.

Goal mode can remain active while Codex uses Plan or Default collaboration mode.
Aimwright can recommend leaving Plan mode or setting/editing a Goal. It does not
pretend that a Markdown response switched Codex modes, and a planning-only
request never authorizes implementation.

## Optional durable planning files

Most work does not need planning files. For genuinely long-lived, cross-task,
compaction-prone, high-risk, or audit-sensitive work, respect the repository's
existing convention or place this under the relevant repository root:

```text
<relevant-repo-root>/.aimwright/goals/<goal-slug>/
├── spec.md   # stable outcome, boundaries, and acceptance contract
└── plan.md   # revisable route, rejected paths, evidence gaps, and next milestone
```

Do not create these files for short tasks, and do not infer permission to write
them from a planning-only request. Contract-changing corrections belong in the
spec; route changes and failed approaches belong in the plan. A completed plan
is not a completed goal.

## Install from the private repository

The GitHub account used by Codex must be able to read the private repository.
With GitHub CLI authentication already configured:

```bash
gh auth setup-git
codex plugin marketplace add RokyZevon/aimwright --ref v0.1.0
codex plugin add aimwright@aimwright
```

Start a new Codex task after installation so skill discovery starts from the
installed snapshot.

To remove both the plugin and its marketplace snapshot:

```bash
codex plugin remove aimwright@aimwright
codex plugin marketplace remove aimwright
```

These commands are release acceptance criteria. They will not be described as
verified until they pass from fresh Codex homes against the exact private tag.

Before that final tag is created, the version-only promotion commit is tested by
its exact SHA on a private validation branch. It is a direct child of the
evaluated candidate and contains no seed ceremony, freeze, run order, or scored
evidence. The candidate's private evidence branch is integrated only into
`release-evidence/v0.1.0`, using the promotion as the merge's first parent. That
merge admits only the exact bound ceremony/freeze/order files and approved
evidence trees. A plainly non-release annotated validation ref is resolved and
installed from a fresh Codex home, then deleted. Its privacy-minimized
attestation remains on that private
`release-evidence/v0.1.0` branch; the final `v0.1.0` tag points to the already
validated promotion commit, not to the evidence commit. If the final live
pointer, tag CI, or tag-based install confirmation fails, the release is not
declared complete and the unannounced private tag is removed while the failure
is investigated.

### Evidence privacy and a future public repository

Release capture never writes authentication environment variables or reusable
credential values. Local executable, home, and temporary paths are replaced
with `<CODEX_BINARY>`, `<CODEX_HOME>`, and `<USER_HOME>` before a transcript is
written. GitHub responses are reduced to fields needed by the verifier; actor
profiles, logins, author names and emails, avatars, and unrelated repository
metadata are discarded. Capture rejects credential patterns, account fields,
and local-user paths before creating a file. Repository validation scans every
file under all three evidence roots, including unreferenced files, and also
scans the eventual `main`/tag payload for credential values, credential-bearing
filenames, and machine-local paths.

The evidence still intentionally contains release telemetry: the canonical
repository name, commit and tag hashes, GitHub run/check/job numeric IDs and
URLs, statuses and timestamps, the Codex version and executable hash, relative
artifact paths, sizes and hashes, sanitized command output, and the synthetic
evaluation prompts, model responses, tool events, token counts, timings, and
grader decisions. None should be treated as a credential, but not all of it is
appropriate for every public project.

The version-only promotion commit—and therefore `main` and `v0.1.0`—does not
contain `evals/seed-ceremony.json`, freeze/order, scored results, or release
attestations. The private `release-evidence/v0.1.0` branch binds the one-shot
ceremony and frozen matrix, effectiveness results, candidate install/CI
evidence, exact-promotion and temporary-ref checks, and final-tag postconditions
to that promotion commit.

Do **not** change repository visibility while `release-evidence/v0.1.0` is
present without reviewing that ref in its own clean worktree and rerunning
`python scripts/validate.py`. Also run the public-payload scan against the exact
`main`/tag tree. The final tag and `main` do not contain or depend on the private
evidence branch, so that branch may be deleted and its remote absence confirmed
before publication. Branch deletion is not a secure-erasure guarantee for
already hosted Git objects. If a scan ever finds a real secret, rotate it
immediately and use GitHub's sensitive-data removal procedure, or a clean
replacement repository, before changing visibility.

## Development and evidence

The product contract is in
[`.aimwright/goals/first-release/spec.md`](.aimwright/goals/first-release/spec.md).
The research basis is in [`docs/research.md`](docs/research.md), and the frozen
effectiveness protocol is in [`evals/protocol-v1.json`](evals/protocol-v1.json).
Fast, repeatable tuning checks live in
[`evals/development-smokes/`](evals/development-smokes/); their records are
explicitly ineligible for release evidence.

Structural checks, successful installation, and shorter prompts do not prove
that a model performs better. Aimwright's first release requires isolated
matched comparisons among bare GPT-5.6 Sol, pinned upstream Superpowers, and the
exact Aimwright candidate, including short-task non-regression and zero-tolerance
authorization and false-completion gates.

## Acknowledgements

Aimwright is an independent project inspired by
[obra/superpowers](https://github.com/obra/superpowers), created by Jesse Vincent
and contributors at Prime Radiant. Superpowers made deliberate brainstorming,
systematic debugging, test-driven development, code review, and evidence before
completion central concerns for coding-agent workflows. Aimwright is an attempt
to carry those goals forward for newer, more autonomous models with a lighter
mechanism.

Aimwright is not affiliated with or endorsed by obra, Jesse Vincent, Prime
Radiant, or the Superpowers project.

## License

MIT. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
