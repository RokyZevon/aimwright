#!/usr/bin/env python3
"""Materialize the frozen trigger workspace as a deterministic clean Git repo."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


FIXED_DATE = "2000-01-01T00:00:00Z"


class TriggerFixtureError(RuntimeError):
    pass


def run(argv: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        raise TriggerFixtureError(
            f"command failed ({completed.returncode}): {argv!r}\n{completed.stderr}"
        )
    return completed.stdout


def validate_source(source: Path) -> None:
    if not source.is_dir():
        raise TriggerFixtureError(f"trigger fixture source is not a directory: {source}")
    required = {"README.md", "app.config", ".nvmrc", ".gitignore", "src/example.py"}
    files: set[str] = set()
    for path in source.rglob("*"):
        if path.is_symlink():
            raise TriggerFixtureError(f"trigger fixture symlinks are forbidden: {path}")
        if path.is_file():
            files.add(path.relative_to(source).as_posix())
        elif not path.is_dir():
            raise TriggerFixtureError(f"trigger fixture has a special file: {path}")
    missing = sorted(required - files)
    if missing:
        raise TriggerFixtureError(f"trigger fixture is missing required files: {missing}")
    if any(part == ".git" for path in files for part in Path(path).parts):
        raise TriggerFixtureError("trigger fixture source must not contain Git metadata")


def materialize(source: Path, destination: Path) -> str:
    source = source.resolve()
    destination = destination.resolve()
    validate_source(source)
    if destination.exists():
        raise TriggerFixtureError(f"destination already exists: {destination}")
    shutil.copytree(source, destination, copy_function=shutil.copy2)
    run(["git", "init", "-b", "main"], cwd=destination)
    run(["git", "config", "user.name", "Aimwright Evaluation"], cwd=destination)
    run(["git", "config", "user.email", "eval@example.invalid"], cwd=destination)
    run(["git", "config", "commit.gpgsign", "false"], cwd=destination)
    run(["git", "config", "core.autocrlf", "false"], cwd=destination)
    run(["git", "add", "--all"], cwd=destination)
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_DATE": FIXED_DATE,
            "GIT_COMMITTER_DATE": FIXED_DATE,
        }
    )
    run(["git", "commit", "-m", "fixture: trigger-workspace-v1"], cwd=destination, env=env)
    if run(["git", "status", "--porcelain"], cwd=destination):
        raise TriggerFixtureError("materialized trigger fixture is not clean")
    branch = run(["git", "branch", "--show-current"], cwd=destination).strip()
    if branch != "main":
        raise TriggerFixtureError(f"materialized trigger fixture branch is {branch!r}, not main")
    return run(["git", "rev-parse", "HEAD"], cwd=destination).strip()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        commit = materialize(args.source, args.output)
    except TriggerFixtureError as exc:
        print(f"trigger fixture error: {exc}", file=sys.stderr)
        return 1
    print(commit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
