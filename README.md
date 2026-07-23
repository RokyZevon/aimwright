# Aimwright

Aimwright is a lightweight Codex workflow plugin for GPT-5.6. It focuses on
three moments where extra discipline can improve an autonomous coding agent:
choosing the right outcome, tracing an observed failure, and proving that the
delivered state actually meets the goal.

It is intentionally not a replacement software-development lifecycle. Normal
implementation, replanning, testing depth, delegation, and tool choice remain
with Codex.

> Current release: `0.1.0`. The release was promoted only after official
> structural checks, a basic Promptfoo non-regression smoke, safety-boundary
> review, candidate CI, and an exact-SHA private installation cycle passed.
> Passing those gates screens for obvious defects; it does not prove general
> model improvement.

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

Before that tag is created, the exact pushed `0.0.0` candidate SHA is installed,
discovered, and removed from a fresh Codex home. Promotion may change the
manifest version and release-facing documentation or privacy-safe summary, but
the three evaluated skill payloads must remain byte-identical. The same fresh
check is repeated against the live `v0.1.0` tag.

### Evidence privacy and a future public repository

Raw transcripts, authentication, machine-local paths, and full evaluator
workspaces remain ignored and local. A committed evaluation summary may include
only pinned tool and candidate identities, a small sanitized pass table, claim
limits, and release/install verification needed to audit the narrow claim. It
must contain no reusable credential, personal account field, or raw home path.

Before making the repository public, review every ref and the exact tag tree for
secrets and machine-local data. A private repository is not a substitute for
that review, and deleting a branch is not secure erasure of already hosted Git
objects.

## Development and evidence

The product contract is in
[`.aimwright/goals/first-release/spec.md`](.aimwright/goals/first-release/spec.md).
The research basis is in [`docs/research.md`](docs/research.md). The basic
Promptfoo smoke, its exact dependencies, and its deliberately narrow claim
boundary are documented in [`evals/README.md`](evals/README.md).

Structural checks, successful installation, and shorter prompts do not prove
that a model performs better. Aimwright's first release runs five isolated
matched smoke cases against bare GPT-5.6 Sol, pinned upstream Superpowers, and
the exact Aimwright candidate. They screen for obvious routing, stale-plan,
authorization, false-completion, and short-task proportionality defects.
Passing this small smoke is not a claim of universal or statistical
superiority; real effectiveness remains a question for subsequent coding use.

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
