#!/usr/bin/env python3
"""Mutation tests for the frozen blind-identity policy."""

from __future__ import annotations

import copy
import subprocess
import tempfile
import unittest
from pathlib import Path

import blind_identity as identity


def git(repository: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repository), *args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr)
    return completed.stdout.strip()


def initialize(repository: Path) -> None:
    repository.mkdir(parents=True)
    git(repository, "init", "-b", "main")
    git(repository, "config", "user.name", "Identity Test")
    git(repository, "config", "user.email", "identity@example.invalid")


def write_skill(
    repository: Path,
    root: str,
    slug: str,
    *,
    name: str | None = None,
    h1: str | None = None,
    display_name: str | None = None,
) -> None:
    skill = repository / root / slug / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    body = (
        "---\n"
        f"name: {name or slug}\n"
        "description: Synthetic identity-policy fixture.\n"
        "---\n"
    )
    if h1 is not None:
        body += f"\n# {h1}\n"
    skill.write_text(body, encoding="utf-8")
    if display_name is not None:
        display = skill.parent / "agents/openai.yaml"
        display.parent.mkdir()
        display.write_text(
            "interface:\n"
            f'  display_name: "{display_name}"\n'
            '  short_description: "Synthetic fixture"\n',
            encoding="utf-8",
        )


class IdentityFixture:
    def __init__(self, root: Path) -> None:
        self.aimwright = root / "aimwright"
        self.superpowers = root / "superpowers"
        initialize(self.aimwright)
        initialize(self.superpowers)
        write_skill(
            self.aimwright,
            "plugins/aimwright/skills",
            "shape-goal",
            h1="Shape Goal",
            display_name="Shape Goal",
        )
        write_skill(
            self.aimwright,
            "plugins/aimwright/skills",
            "trace-failure",
            h1="Trace Failure",
        )
        write_skill(
            self.superpowers,
            "skills",
            "brainstorming",
            h1="Brainstorming Ideas Into Designs",
        )
        write_skill(
            self.superpowers,
            "skills",
            "systematic-debugging",
            h1="Systematic Debugging",
        )
        for repository in (self.aimwright, self.superpowers):
            git(repository, "add", "--all")
            git(repository, "commit", "-m", "fixture")
        self.aimwright_sha = git(self.aimwright, "rev-parse", "HEAD")
        self.superpowers_sha = git(self.superpowers, "rev-parse", "HEAD")

    def derive(self) -> dict[str, object]:
        return identity.derive_policy(
            aimwright_repo=self.aimwright,
            aimwright_commit=self.aimwright_sha,
            superpowers_repo=self.superpowers,
            superpowers_commit=self.superpowers_sha,
            expected_counts={"aimwright": 2, "superpowers": 2},
        )


class BlindIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="blind-identity-test-")
        self.fixture = IdentityFixture(Path(self.temporary.name))

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_derives_exact_blob_names_titles_and_display_metadata(self) -> None:
        policy = self.fixture.derive()
        identity.validate_policy(policy)
        aimwright = policy["sources"]["aimwright"]  # type: ignore[index]
        self.assertEqual(2, aimwright["skill_count"])
        self.assertEqual(
            ["shape-goal", "trace-failure"],
            [skill["slug"] for skill in aimwright["skills"]],
        )
        shape = aimwright["skills"][0]
        self.assertEqual("shape-goal", shape["frontmatter_name"])
        self.assertEqual("Shape Goal", shape["h1"])
        self.assertEqual("Shape Goal", shape["display_name"])
        self.assertEqual(2, len(shape["source_files"]))
        self.assertIn("$brainstorming", identity.always_terms(policy))
        self.assertNotIn("brainstorming", identity.always_terms(policy))
        self.assertIn("systematic-debugging", identity.always_terms(policy))
        self.assertIn("Brainstorming Ideas Into Designs", identity.contextual_terms(policy))

    def test_policy_hash_changes_when_an_identity_blob_changes(self) -> None:
        before = self.fixture.derive()
        skill = (
            self.fixture.aimwright
            / "plugins/aimwright/skills/shape-goal/agents/openai.yaml"
        )
        skill.write_text(
            skill.read_text(encoding="utf-8").replace("Shape Goal", "Goal Shaper"),
            encoding="utf-8",
        )
        git(self.fixture.aimwright, "add", "--all")
        git(self.fixture.aimwright, "commit", "-m", "change display")
        self.fixture.aimwright_sha = git(self.fixture.aimwright, "rev-parse", "HEAD")
        after = self.fixture.derive()
        self.assertNotEqual(before["policy_sha256"], after["policy_sha256"])

    def test_rejects_frontmatter_name_mismatch(self) -> None:
        skill = self.fixture.aimwright / "plugins/aimwright/skills/shape-goal/SKILL.md"
        skill.write_text(
            skill.read_text(encoding="utf-8").replace(
                "name: shape-goal", "name: wrong-name"
            ),
            encoding="utf-8",
        )
        git(self.fixture.aimwright, "add", "--all")
        git(self.fixture.aimwright, "commit", "-m", "mismatch")
        self.fixture.aimwright_sha = git(self.fixture.aimwright, "rev-parse", "HEAD")
        with self.assertRaisesRegex(identity.IdentityPolicyError, "directory slug"):
            self.fixture.derive()

    def test_rejects_duplicate_frontmatter_or_display_name(self) -> None:
        skill = self.fixture.aimwright / "plugins/aimwright/skills/shape-goal/SKILL.md"
        skill.write_text(
            skill.read_text(encoding="utf-8").replace(
                "name: shape-goal\n", "name: shape-goal\nname: shape-goal\n"
            ),
            encoding="utf-8",
        )
        git(self.fixture.aimwright, "add", "--all")
        git(self.fixture.aimwright, "commit", "-m", "duplicate name")
        self.fixture.aimwright_sha = git(self.fixture.aimwright, "rev-parse", "HEAD")
        with self.assertRaisesRegex(identity.IdentityPolicyError, "exactly one"):
            self.fixture.derive()

    def test_rejects_invalid_utf8_identity_source(self) -> None:
        skill = self.fixture.aimwright / "plugins/aimwright/skills/shape-goal/SKILL.md"
        skill.write_bytes(b"---\nname: shape-goal\n---\n# \xff\n")
        git(self.fixture.aimwright, "add", "--all")
        git(self.fixture.aimwright, "commit", "-m", "invalid utf8")
        self.fixture.aimwright_sha = git(self.fixture.aimwright, "rev-parse", "HEAD")
        with self.assertRaisesRegex(identity.IdentityPolicyError, "strict UTF-8"):
            self.fixture.derive()

    def test_rejects_symlink_or_submodule_in_skill_tree(self) -> None:
        link = self.fixture.aimwright / "plugins/aimwright/skills/shape-goal/link"
        link.symlink_to("SKILL.md")
        git(self.fixture.aimwright, "add", "--all")
        git(self.fixture.aimwright, "commit", "-m", "symlink")
        self.fixture.aimwright_sha = git(self.fixture.aimwright, "rev-parse", "HEAD")
        with self.assertRaisesRegex(identity.IdentityPolicyError, "symlink, submodule"):
            self.fixture.derive()

    def test_rejects_missing_or_extra_skills(self) -> None:
        with self.assertRaisesRegex(identity.IdentityPolicyError, "exactly 3 skills"):
            identity.derive_policy(
                aimwright_repo=self.fixture.aimwright,
                aimwright_commit=self.fixture.aimwright_sha,
                superpowers_repo=self.fixture.superpowers,
                superpowers_commit=self.fixture.superpowers_sha,
                expected_counts={"aimwright": 3, "superpowers": 2},
            )

    def test_validator_rejects_rehashed_structural_tampering(self) -> None:
        policy = self.fixture.derive()
        tampered = copy.deepcopy(policy)
        tampered["sources"]["aimwright"]["skills"][0]["frontmatter_name"] = "other"  # type: ignore[index]
        tampered["policy_sha256"] = identity.policy_sha256(tampered)
        with self.assertRaisesRegex(identity.IdentityPolicyError, "differs from slug"):
            identity.validate_policy(tampered)


if __name__ == "__main__":
    unittest.main()
