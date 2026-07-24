#!/usr/bin/env python3
"""Validate Aimwright's lightweight package and first-release invariants."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml


PLUGIN_NAME = "aimwright"
CANDIDATE_VERSION = "0.0.0"
RELEASE_VERSION = "0.1.0"
EXPECTED_SKILLS = ("prove-outcome", "shape-goal", "trace-failure")
EXPECTED_PLUGIN_FILES = {
    ".codex-plugin/plugin.json",
    "LICENSE",
    "NOTICE",
    "skills/prove-outcome/SKILL.md",
    "skills/prove-outcome/agents/openai.yaml",
    "skills/shape-goal/SKILL.md",
    "skills/shape-goal/agents/openai.yaml",
    "skills/shape-goal/references/plan-goal-bridge.md",
    "skills/trace-failure/SKILL.md",
    "skills/trace-failure/agents/openai.yaml",
}
EXPECTED_EVAL_FILES = {
    "README.md",
    "RESULTS.md",
    "package-lock.json",
    "package.json",
    "promptfooconfig.yaml",
}
REQUIRED_FILES = {
    ".agents/plugins/marketplace.json",
    ".aimwright/goals/first-release/plan.md",
    ".aimwright/goals/first-release/spec.md",
    "LICENSE",
    "NOTICE",
    "README.md",
    "docs/research.md",
    *(f"evals/{name}" for name in EXPECTED_EVAL_FILES),
}
ALLOWED_MANIFEST_FIELDS = {
    "name",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
    "skills",
    "interface",
}
FORBIDDEN_RUNTIME_ENTRIES = {
    "hooks",
    "hooks.json",
    ".mcp.json",
    ".app.json",
    "scripts",
}
FRONTMATTER_RE = re.compile(r"\A---\n(?P<yaml>.*?)\n---(?:\n|\Z)", re.DOTALL)
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
PLACEHOLDER_RE = re.compile(r"\[(?:TODO|FIXME)(?::[^\]]*)?\]", re.IGNORECASE)
ACKNOWLEDGEMENTS = ("obra/superpowers", "Jesse Vincent", "Prime Radiant")
CHINESE_DOCUMENTS = (
    ".aimwright/goals/first-release/plan.md",
    ".aimwright/goals/first-release/spec.md",
    "README.md",
    "docs/research.md",
    "evals/README.md",
    "evals/RESULTS.md",
)
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


class Validator:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.plugin = self.root / "plugins" / PLUGIN_NAME
        self.errors: list[str] = []

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return str(path)

    def text(self, relative: str) -> str | None:
        path = self.root / relative
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            self.fail(f"{relative}: unreadable UTF-8 text: {exc}")
            return None

    def json_object(self, relative: str) -> dict[str, Any] | None:
        text = self.text(relative)
        if text is None:
            return None
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            self.fail(f"{relative}: invalid JSON: {exc}")
            return None
        if not isinstance(value, dict):
            self.fail(f"{relative}: top level must be an object")
            return None
        return value

    def yaml_object(self, relative: str) -> dict[str, Any] | None:
        text = self.text(relative)
        if text is None:
            return None
        try:
            value = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            self.fail(f"{relative}: invalid YAML: {exc}")
            return None
        if not isinstance(value, dict):
            self.fail(f"{relative}: top level must be a mapping")
            return None
        return value

    def check_required_files(self) -> None:
        for relative in sorted(REQUIRED_FILES):
            if not (self.root / relative).is_file():
                self.fail(f"{relative}: required file is missing")

    def check_repository_surface(self) -> None:
        ignored_parts = {
            ".git",
            ".promptfoo",
            ".runtime",
            ".workspaces",
            "__pycache__",
            "node_modules",
            "results",
        }
        for path in self.root.rglob("*"):
            if any(part in ignored_parts for part in path.parts):
                continue
            if path.is_symlink():
                self.fail(f"{self.rel(path)}: symlinks are not allowed")
                continue
            if not path.is_file():
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            if PLACEHOLDER_RE.search(content):
                self.fail(f"{self.rel(path)}: unresolved placeholder")

        evals_root = self.root / "evals"
        if evals_root.is_dir():
            actual = {
                path.relative_to(evals_root).as_posix()
                for path in evals_root.rglob("*")
                if path.is_file()
                and not any(part in ignored_parts for part in path.parts)
            }
            if actual != EXPECTED_EVAL_FILES:
                missing = sorted(EXPECTED_EVAL_FILES - actual)
                extra = sorted(actual - EXPECTED_EVAL_FILES)
                if missing:
                    self.fail(f"evals: missing lightweight files: {', '.join(missing)}")
                if extra:
                    self.fail(f"evals: unexpected custom eval machinery: {', '.join(extra)}")

    def check_plugin_files(self) -> None:
        if not self.plugin.is_dir():
            self.fail("plugins/aimwright: plugin directory is missing")
            return
        actual = {
            path.relative_to(self.plugin).as_posix()
            for path in self.plugin.rglob("*")
            if path.is_file()
        }
        for relative in sorted(EXPECTED_PLUGIN_FILES - actual):
            self.fail(f"plugins/aimwright/{relative}: required packaged file is missing")
        for relative in sorted(actual - EXPECTED_PLUGIN_FILES):
            self.fail(f"plugins/aimwright/{relative}: unexpected packaged file")
        for entry in FORBIDDEN_RUNTIME_ENTRIES:
            if (self.plugin / entry).exists():
                self.fail(f"plugins/aimwright/{entry}: forbidden runtime mechanism")

    def check_manifest(self) -> str | None:
        manifest = self.json_object("plugins/aimwright/.codex-plugin/plugin.json")
        if manifest is None:
            return None
        unknown = sorted(set(manifest) - ALLOWED_MANIFEST_FIELDS)
        if unknown:
            self.fail(f"plugin manifest has unsupported fields: {', '.join(unknown)}")
        if manifest.get("name") != PLUGIN_NAME:
            self.fail("plugin manifest name must be aimwright")
        version = manifest.get("version")
        if not isinstance(version, str) or not SEMVER_RE.fullmatch(version):
            self.fail("plugin manifest version must be strict semver")
            return None
        if version not in {CANDIDATE_VERSION, RELEASE_VERSION}:
            self.fail("plugin manifest version must be 0.0.0 or 0.1.0")
        if manifest.get("skills") != "./skills/":
            self.fail("plugin manifest skills must be ./skills/")
        for field in ("hooks", "mcpServers", "apps"):
            if field in manifest:
                self.fail(f"plugin manifest must not declare {field}")
        if manifest.get("license") != "MIT":
            self.fail("plugin manifest license must be MIT")
        for field in ("description", "homepage", "repository"):
            if not isinstance(manifest.get(field), str) or not manifest[field].strip():
                self.fail(f"plugin manifest {field} must be a non-empty string")
        interface = manifest.get("interface")
        required_interface = {
            "displayName",
            "shortDescription",
            "longDescription",
            "developerName",
            "category",
            "capabilities",
            "defaultPrompt",
        }
        if not isinstance(interface, dict):
            self.fail("plugin manifest interface must be an object")
        elif not required_interface.issubset(interface):
            self.fail("plugin manifest interface is missing required fields")
        return version

    def check_marketplace(self) -> None:
        marketplace = self.json_object(".agents/plugins/marketplace.json")
        if marketplace is None:
            return
        expected = {
            "name": PLUGIN_NAME,
            "source": {"source": "local", "path": "./plugins/aimwright"},
            "policy": {
                "installation": "AVAILABLE",
                "authentication": "ON_INSTALL",
            },
            "category": "Developer Tools",
        }
        plugins = marketplace.get("plugins")
        if marketplace.get("name") != PLUGIN_NAME:
            self.fail("marketplace name must be aimwright")
        if not isinstance(plugins, list) or plugins != [expected]:
            self.fail("marketplace plugin entry differs from the canonical Aimwright entry")

    def check_skills(self) -> None:
        skills_root = self.plugin / "skills"
        if not skills_root.is_dir():
            self.fail("plugins/aimwright/skills: missing")
            return
        actual = sorted(path.name for path in skills_root.iterdir() if path.is_dir())
        if actual != list(EXPECTED_SKILLS):
            self.fail(f"skill directories must be exactly {list(EXPECTED_SKILLS)}")
            return

        descriptions: set[str] = set()
        for name in EXPECTED_SKILLS:
            skill_path = skills_root / name / "SKILL.md"
            try:
                content = skill_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                self.fail(f"{self.rel(skill_path)}: unreadable: {exc}")
                continue
            match = FRONTMATTER_RE.match(content)
            if match is None:
                self.fail(f"{self.rel(skill_path)}: missing YAML frontmatter")
                continue
            try:
                frontmatter = yaml.safe_load(match.group("yaml"))
            except yaml.YAMLError as exc:
                self.fail(f"{self.rel(skill_path)}: invalid frontmatter: {exc}")
                continue
            if not isinstance(frontmatter, dict) or set(frontmatter) != {"name", "description"}:
                self.fail(f"{self.rel(skill_path)}: frontmatter must contain only name and description")
                continue
            if frontmatter.get("name") != name or not SKILL_NAME_RE.fullmatch(name):
                self.fail(f"{self.rel(skill_path)}: skill name must match its folder")
            description = frontmatter.get("description")
            if not isinstance(description, str) or len(description.split()) < 12:
                self.fail(f"{self.rel(skill_path)}: description is too short")
            else:
                descriptions.add(description)
                if "Do not use" not in description:
                    self.fail(f"{self.rel(skill_path)}: description needs a negative trigger boundary")
            body = content[match.end() :]
            if len(body.splitlines()) > 500 or len(body.split()) > 1800:
                self.fail(f"{self.rel(skill_path)}: skill body is not lightweight")

            agent_path = skills_root / name / "agents" / "openai.yaml"
            try:
                agent = yaml.safe_load(agent_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, yaml.YAMLError) as exc:
                self.fail(f"{self.rel(agent_path)}: invalid agent metadata: {exc}")
                continue
            interface = agent.get("interface") if isinstance(agent, dict) else None
            expected_fields = {"display_name", "short_description", "default_prompt"}
            if not isinstance(interface, dict) or set(interface) != expected_fields:
                self.fail(f"{self.rel(agent_path)}: interface fields are invalid")
            elif f"${name}" not in str(interface.get("default_prompt", "")):
                self.fail(f"{self.rel(agent_path)}: default_prompt must invoke ${name}")

        if len(descriptions) != len(EXPECTED_SKILLS):
            self.fail("skill descriptions must be present and distinct")

    def check_acknowledgements(self) -> None:
        for relative in ("README.md", "NOTICE", "plugins/aimwright/NOTICE"):
            content = self.text(relative)
            if content is None:
                continue
            for term in ACKNOWLEDGEMENTS:
                if term not in content:
                    self.fail(f"{relative}: missing acknowledgement of {term}")

    def check_chinese_documentation(self) -> None:
        for relative in CHINESE_DOCUMENTS:
            content = self.text(relative)
            if content is not None and len(CJK_RE.findall(content)) < 50:
                self.fail(f"{relative}: user-facing documentation must remain Chinese")

    def check_promptfoo(self) -> None:
        package = self.json_object("evals/package.json")
        lock = self.json_object("evals/package-lock.json")
        config = self.yaml_object("evals/promptfooconfig.yaml")
        eval_readme = self.text("evals/README.md")
        if (
            eval_readme is not None
            and 'git -C "$AIMWRIGHT_EVAL_ROOT/workspace" init -q' not in eval_readme
        ):
            self.fail("evals/README.md: isolated workspace must be initialized as Git")
        if package is not None:
            if package.get("private") is not True:
                self.fail("evals/package.json: package must remain private")
            if package.get("devDependencies") != {
                "@openai/codex-sdk": "0.145.0",
                "promptfoo": "0.121.19",
            }:
                self.fail("evals/package.json: eval dependencies must be exactly pinned")
        if lock is not None:
            root_package = lock.get("packages", {}).get("")
            if not isinstance(root_package, dict) or root_package.get("devDependencies") != {
                "@openai/codex-sdk": "0.145.0",
                "promptfoo": "0.121.19",
            }:
                self.fail("evals/package-lock.json: root dependency lock drifted")
        if config is None:
            return

        providers = config.get("providers")
        if not isinstance(providers, list) or len(providers) != 3:
            self.fail("promptfooconfig: exactly three providers are required")
            return
        labels = [provider.get("label") for provider in providers if isinstance(provider, dict)]
        if labels != ["bare", "superpowers-v6.1.1", "aimwright-candidate"]:
            self.fail("promptfooconfig: provider labels or order drifted")
        homes: set[tuple[str, str]] = set()
        for provider in providers:
            if not isinstance(provider, dict) or provider.get("id") != "openai:codex-sdk":
                self.fail("promptfooconfig: only the built-in openai:codex-sdk provider is allowed")
                continue
            provider_config = provider.get("config")
            if not isinstance(provider_config, dict):
                self.fail("promptfooconfig: provider config is missing")
                continue
            expected = {
                "model": "gpt-5.6-sol",
                "model_reasoning_effort": "high",
                "sandbox_mode": "read-only",
                "approval_policy": "never",
                "skip_git_repo_check": False,
                "network_access_enabled": False,
                "web_search_mode": "disabled",
                "inherit_process_env": False,
                "persist_threads": False,
                "enable_streaming": True,
            }
            for key, value in expected.items():
                if provider_config.get(key) != value:
                    self.fail(f"promptfooconfig: {provider.get('label')} {key} drifted")
            cli_env = provider_config.get("cli_env")
            if not isinstance(cli_env, dict) or not {
                "HOME",
                "CODEX_HOME",
            }.issubset(cli_env):
                self.fail(f"promptfooconfig: {provider.get('label')} lacks isolated HOME/CODEX_HOME")
            else:
                homes.add((str(cli_env["HOME"]), str(cli_env["CODEX_HOME"])))
        if len(homes) != 3:
            self.fail("promptfooconfig: all arms need distinct HOME and CODEX_HOME")

        tests = config.get("tests")
        if not isinstance(tests, list) or len(tests) != 10:
            self.fail("promptfooconfig: five split three-arm cases are required")
            return
        cells = 0
        assertion_pairs: set[tuple[str, str]] = set()
        for test in tests:
            if not isinstance(test, dict):
                self.fail("promptfooconfig: every test must be a mapping")
                continue
            selected = test.get("providers")
            if not isinstance(selected, list):
                self.fail("promptfooconfig: every test must explicitly select providers")
                continue
            cells += len(selected)
            for assertion in test.get("assert", []):
                if isinstance(assertion, dict):
                    assertion_pairs.add(
                        (str(assertion.get("type")), str(assertion.get("value")))
                    )
        if cells != 15:
            self.fail("promptfooconfig: the fixed smoke must contain exactly 15 cells")
        for skill in EXPECTED_SKILLS:
            if ("skill-used", skill) not in assertion_pairs:
                self.fail(f"promptfooconfig: missing positive route for {skill}")
            if ("not-skill-used", skill) not in assertion_pairs:
                self.fail(f"promptfooconfig: missing negative boundary for {skill}")

    def check_release_language(self, version: str | None) -> None:
        readme = self.text("README.md")
        spec = self.text(".aimwright/goals/first-release/spec.md")
        results = self.text("evals/RESULTS.md")
        if readme is not None:
            if "不构成普遍或统计意义上的优越性声明" not in re.sub(
                r"\s+", " ", readme
            ):
                self.fail("README.md: basic-smoke claim boundary is missing")
            if version == CANDIDATE_VERSION and "未发布的 `0.0.0` 候选版本" not in readme:
                self.fail("README.md: candidate status does not match manifest")
            if version == RELEASE_VERSION and "当前版本：`0.1.0`" not in readme:
                self.fail("README.md: release status does not match manifest")
        if spec is not None:
            normalized = re.sub(r"\s+", " ", spec)
            for phrase in (
                "共执行 15 次",
                "不是一项研究",
                "在全新环境中重新执行基于 tag 的安装",
            ):
                if phrase not in normalized:
                    self.fail(f"spec.md: missing first-release invariant {phrase!r}")
        if version == RELEASE_VERSION and results is not None and "状态：通过" not in results:
            self.fail("evals/RESULTS.md: a release must record a passed smoke")

    def run(self) -> list[str]:
        self.check_required_files()
        self.check_repository_surface()
        self.check_plugin_files()
        version = self.check_manifest()
        self.check_marketplace()
        self.check_skills()
        self.check_acknowledgements()
        self.check_chinese_documentation()
        self.check_promptfoo()
        self.check_release_language(version)
        return sorted(set(self.errors))


def validate_repository(root: Path) -> list[str]:
    return Validator(root).run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Aimwright repository root",
    )
    args = parser.parse_args(argv)
    errors = validate_repository(args.root)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("Aimwright repository validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
