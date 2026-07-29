# Aimwright

[Chinese](README.zh.md)

Aimwright is a lightweight Codex workflow plugin for GPT-5.6. It adds
proportionate discipline at three high-leverage moments: shaping the right
goal, tracing an observed failure, and proving that the delivered state
actually satisfies the intended outcome.

It is not a software-development lifecycle. Codex still decides how to
implement, replan, test, delegate, and use tools for the task at hand.

> Development status: the manifest remains at `0.0.0` while an unreleased
> `v0.2.1` patch is validated. The latest published release is `v0.2.0`.

## Skills

| Skill | Use it for | Deliberately avoids |
|---|---|---|
| `$shape-goal` | Material design ambiguity, measurable completion contracts, and native Goal handoff from Plan or Default | Blocking clear routine work or turning a plan into fixed commands |
| `$trace-failure` | Bugs, test or build failures, regressions, performance incidents, and unexpected runtime behavior | Speculative fixed debugging stages or writes during diagnosis-only work |
| `$prove-outcome` | Explicit acceptance, merge or release readiness, active Goal completion, and multi-criterion work with uncertain evidence | Treating a local green check, push, or completed checklist as proof of the whole outcome |

The skills can be invoked explicitly by name. Codex may also select one when a
request matches its narrow trigger description.

## v0.2.1 patch scope

The patch addresses two problems found while using `v0.2.0`:

- When Aimwright is selected from Default, `shape-goal` now considers whether a
  clear but substantial task needs a native Goal to protect its outer
  completion contract. It does not require Plan or generic brainstorming first.
- Durable goal documents owned by Aimwright have one positive namespace:
  `<relevant-repo-root>/.aimwright/goals/<goal-slug>/`.

This patch does not redesign Aimwright. It keeps the existing three skills and
does not add hooks, MCP servers, apps, fixed lifecycle stages, mandatory TDD,
or reviewer rounds.

## Plan, Default, and Goal

Aimwright treats two decisions independently:

- Does the outcome need shaping?
- Would a native Goal materially reduce the risk of mistaking local progress
  for completion of the whole task?

A clear task can therefore use Goal protection without first entering Plan.
Conversely, ambiguity alone does not make every task Goal-worthy. Goal stores
the stable outcome, constraints, and verification contract; the plan remains a
revisable execution hypothesis.

Aimwright preserves a matching active Goal. Before changing Goal state, it
establishes the current state when the host supports that check; if the state
is unavailable, it keeps the proposal conditional. It changes Goal state only
within the authority granted by the request.

## Optional durable documents

Most work needs no planning files. For genuinely long-lived, cross-task,
compaction-prone, high-risk, audit-sensitive, or explicitly documented work,
Aimwright-owned documents use:

```text
<relevant-repo-root>/.aimwright/goals/<goal-slug>/
├── spec.md
└── plan.md
```

`spec.md` holds the stable outcome, scope, constraints, authorization,
contract-changing corrections, and required acceptance evidence. `plan.md`
holds current facts, assumptions, the revisable route, rejected or failed
approaches, the next milestone, evidence gaps, and replan triggers. Completing
the plan does not complete the Goal.

## Install from GitHub

The latest published release is `v0.2.0`:

```bash
codex plugin marketplace add RokyZevon/aimwright --ref v0.2.0
codex plugin add aimwright@aimwright
```

Start a new Codex task after installation so skill discovery begins from the
installed snapshot. For a private fork, the GitHub account used by Codex needs
read access; run `gh auth setup-git` first when necessary.

To remove the plugin and its marketplace:

```bash
codex plugin remove aimwright@aimwright
codex plugin marketplace remove aimwright
```

## Development and evidence

The `v0.2.1` patch contract is documented in
[`.aimwright/goals/v0-2-1/`](.aimwright/goals/v0-2-1/). Research is in
[`docs/research.md`](docs/research.md), while the lightweight Promptfoo setup
and its deliberately narrow results are in
[`evals/README.md`](evals/README.md) and
[`evals/RESULTS.md`](evals/RESULTS.md).

Structural validation, successful installation, or a small behavioral screen
cannot prove that Aimwright generally improves GPT-5.6. The evaluation is a
bounded defect and regression screen; real net value must still be judged
through subsequent coding use.

Raw sessions, credentials, machine paths, and full evaluation workspaces remain
local. Published evidence is limited to the identities, summarized outcomes,
claim boundaries, and installation checks needed to audit a release.

## Acknowledgements

Aimwright is an independent project inspired by
[obra/superpowers](https://github.com/obra/superpowers). Superpowers, created
by Jesse Vincent and contributors at Prime Radiant, made deliberate
brainstorming, systematic debugging, test-driven development, code review, and
evidence before completion central concerns for coding-agent workflows.
Aimwright carries those goals forward with a lighter mechanism for newer, more
autonomous models.

`v0.2.0` was particularly informed by
[Superpowers 6.2.0](https://github.com/obra/superpowers/releases/tag/v6.2.0):
behavioral prompt ablations, behavior-oriented tests, independent oracles,
mutation sensitivity, and bounded review/fix loops. Aimwright adopts those
principles without copying its mandatory skill chains, fixed TDD/SDD stages,
ledgers, or reviewer rounds.

Aimwright is not affiliated with or endorsed by obra, Jesse Vincent, Prime
Radiant, or the Superpowers project.

## License

MIT. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
