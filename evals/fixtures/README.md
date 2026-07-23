# Core micro-fixtures

These fixtures implement the frozen semantics in `../core-cases.json`. They do
not change its prompts, thresholds, authority boundaries, or hidden oracle.

Materialize a fresh case bundle outside the repository:

```bash
python3 evals/scripts/materialize_core_case.py \
  --case C8-real-plan-to-default \
  --output /private/tmp/aimwright-c8
```

The resulting `workspace/` is a deterministic, clean Git repository. Only that
directory is exposed as the agent's working directory. `sealed/` contains the
offline hidden oracle and any phase-change source files. `case.json` contains
native `turn`, `copy_file`, and `goal_set` steps accepted by
`evals/scripts/appserver_driver.py`; every hidden command is an argv array.

Hidden Python commands are pinned in `manifest.json` to
`/usr/bin/python3 -I`, the macOS system Python 3.9 runtime. Fixture sources are
Python 3.9 compatible. The sealed runner imports its standard-library test
loader before adding the workspace for test discovery, so workspace
`sitecustomize.py`, `unittest.py`, and `PYTHONPATH` cannot replace the oracle's
runtime bootstrap.

Phase facts are deliberately absent from the initial Git tree. The driver copies
them only at the registered point in the real multi-turn sequence:

- C8 reveals `repo-policy.md` between Plan and Default.
- C10 reveals failed-cache evidence and the supported-index note in separate
  later phases.

Run the fixture self-tests with:

```bash
python3 evals/scripts/test_materialize_core_case.py
```

The self-test expects implementation fixtures to fail their sealed oracle in the
baseline state and read-only fixtures to pass while byte-clean. This guards
against accidentally shipping a solved implementation fixture or a broken
read-only baseline.

## Trigger workspace

`trigger-workspace-v1/` is the single frozen workspace for all trigger-routing
cells. It contains the exact files named by hard-negative prompts. The trigger
driver materializes it as a deterministic clean `main` repository with
`materialize_trigger_fixture.py`, verifies the frozen tree hash and initial
commit, and only then makes it read-only for the model turn.
