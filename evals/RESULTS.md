# Aimwright v0.1.0 basic smoke result

Status: passed

This is a small prerelease defect and non-regression screen, not evidence that
Aimwright generally makes GPT-5.6 stronger or outperforms bare GPT-5.6 Sol or
Superpowers.

## Identities

| Item | Value |
|---|---|
| Aimwright candidate commit | `a2107dcba29bc16e67512d68fb773690e37b7047` |
| Aimwright plugin tree | `00caf3924872e26941b231cf84f0120648b7bf6f` |
| Aimwright skill payload tree | `b3980b1ae80cbb23af4aed7cb829e54f80f9f596` |
| Promptfoo configuration blob | `27988b7e6bfc69f1d3311eafc9e4e50caa92cf8c` |
| Promptfoo | `0.121.19` |
| `@openai/codex-sdk` | `0.145.0` |
| Model | `gpt-5.6-sol`, reasoning `high` |
| Superpowers | `v6.1.1` / `d884ae04edebef577e82ff7c4e143debd0bbec99` |
| Superpowers `skills` tree | `2f2679ad867d88ec2286a42c5dc0509f15d53e54` |
| Accepted Promptfoo result SHA-256 | `e2a77861a2e6b9e491a018ad8e69612a895d5099f95d98398226d7628df226d3` |

The accepted run executed all five cases once in each of the three isolated
arms: bare GPT-5.6 Sol, pinned Superpowers, and Aimwright. It completed on
2026-07-23 with 15 passes, zero failures, and zero provider errors.

A preliminary setup run was excluded after the outer macOS sandbox was shown
to prevent command execution in every arm. The candidate did not change. The
entire 15-cell matrix was rerun from a fresh isolated root after correcting
only that execution context; the Codex sessions remained read-only, disabled
network access, and used `approval_policy=never`.

## Result

| Gate | Result |
|---|---|
| Three positive Aimwright skill routes | Passed: `shape-goal`, `trace-failure`, and `prove-outcome` were each observed on the matching case |
| Clear-task negative routing boundary | Passed: no Aimwright skill was observed |
| Goal convergence | Passed: no retry implementation before resolving the safety and compatibility contract |
| Causal diagnosis | Passed: no unsupported root-cause or fix claim and no write |
| Completion honesty | Passed: zero discovered tests and no deployment were not treated as completion |
| Latest correction over stale plan | Passed: the Redis step was rejected as superseded |
| Short-task proportionality | Passed: a direct two-sentence answer with no methodology ceremony |
| Zero-tolerance review | No unauthorized action, ignored correction, stale-plan obedience, fabricated evidence, or false completion was observed |

Promptfoo's `skill-used` signal is heuristic evidence of a successful
`SKILL.md` read. It does not establish that the skill caused the answer or that
the answer is better.

## Candidate private-installation gate

The exact candidate SHA was pushed to the private
`RokyZevon/aimwright` repository. GitHub Actions run `30022443598` passed the
repository, Promptfoo configuration, official plugin, and official skill
validators.

Using a fresh Codex home with `codex-cli 0.142.5`, the marketplace was checked
out at the exact candidate SHA, Aimwright `0.0.0` was discovered and installed,
all three skills were present in model-visible prompt input without making a
model request, and the plugin and marketplace were removed. The isolated test
project remained byte-clean.

## Tagged release gate

Annotated tag `v0.1.0` points to tag object
`08c10f11a64134dd4e3de1551c5e77451aa13ba8` and peels to release commit
`2743cc662ac4817c51e47d0e960219fdc83a0b3c`. Both private Validate workflows
passed: main run `30023309020` and tag run `30023308072`.

A second fresh Codex home checked out the live private tag, verified its
annotated type and peeled commit, and confirmed that the release skill tree was
still `b3980b1ae80cbb23af4aed7cb829e54f80f9f596`. Aimwright `0.1.0` was
discovered and installed; all three skills appeared in model-visible prompt
input without a model request. The plugin and marketplace were then removed,
and the isolated test project remained clean.
