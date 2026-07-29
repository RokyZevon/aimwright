#!/usr/bin/env python3
"""Validate Aimwright's lightweight package and v0.2.1 release invariants."""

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
RELEASE_VERSION = "0.2.1"
EXPECTED_SKILLS = ("prove-outcome", "shape-goal", "trace-failure")
V010_EVIDENCE_SKILL_WORDS = 1073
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
    ".aimwright/goals/v0-2-0/plan.md",
    ".aimwright/goals/v0-2-0/spec.md",
    ".aimwright/goals/v0-2-1/plan.md",
    ".aimwright/goals/v0-2-1/spec.md",
    "LICENSE",
    "NOTICE",
    "README.md",
    "README.zh.md",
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
    ".aimwright/goals/v0-2-0/plan.md",
    ".aimwright/goals/v0-2-0/spec.md",
    ".aimwright/goals/v0-2-1/plan.md",
    ".aimwright/goals/v0-2-1/spec.md",
    "README.zh.md",
    "docs/research.md",
    "evals/README.md",
    "evals/RESULTS.md",
)
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
RUNTIME_ENGLISH_FILES = tuple(
    f"plugins/aimwright/{relative}"
    for relative in sorted(EXPECTED_PLUGIN_FILES)
    if relative.endswith((".json", ".md", ".yaml"))
)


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
            self.fail("plugin manifest version must be 0.0.0 or 0.2.1")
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
        evidence_skill_words = 0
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
            if name in {"prove-outcome", "trace-failure"}:
                evidence_skill_words += len(content.split())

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
        if evidence_skill_words >= V010_EVIDENCE_SKILL_WORDS:
            self.fail(
                "prove-outcome and trace-failure must remain smaller than "
                f"the v0.1.0 baseline of {V010_EVIDENCE_SKILL_WORDS} words"
            )

    def check_goal_handoff_contract(self) -> None:
        skill = self.text("plugins/aimwright/skills/shape-goal/SKILL.md")
        manifest = self.json_object("plugins/aimwright/.codex-plugin/plugin.json")
        durable_path = "<relevant-repo-root>/.aimwright/goals/<goal-slug>/"

        if skill is not None:
            frontmatter = FRONTMATTER_RE.match(skill)
            description = frontmatter.group("yaml") if frontmatter is not None else ""
            if "Plan or Default" not in description:
                self.fail("shape-goal: Plan and Default trigger must remain in frontmatter")
            if durable_path not in skill:
                self.fail(
                    "shape-goal: parent skill must own the Aimwright "
                    "durable-document path"
                )

        manifest_interface = (
            manifest.get("interface") if isinstance(manifest, dict) else None
        )
        prompts = (
            manifest_interface.get("defaultPrompt")
            if isinstance(manifest_interface, dict)
            else None
        )
        if (
            not isinstance(prompts, list)
            or not prompts
            or "native Codex Goal" not in str(prompts[0])
        ):
            self.fail("plugin starter prompt must surface native Codex Goal judgment")

    def check_acknowledgements(self) -> None:
        for relative in (
            "README.md",
            "README.zh.md",
            "NOTICE",
            "plugins/aimwright/NOTICE",
        ):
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

        readme = self.text("README.md")
        if readme is not None:
            if CJK_RE.search(readme) is not None:
                self.fail("README.md: canonical documentation must remain English")
            if "[Chinese](README.zh.md)" not in readme:
                self.fail("README.md: missing link to README.zh.md")

        readme_zh = self.text("README.zh.md")
        if readme_zh is not None and "[English](README.md)" not in readme_zh:
            self.fail("README.zh.md: missing link to README.md")

        for relative in RUNTIME_ENGLISH_FILES:
            content = self.text(relative)
            if content is not None and CJK_RE.search(content) is not None:
                self.fail(f"{relative}: runtime content must remain English")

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
        expected_labels = ["aimwright-v0.2.0", "aimwright-candidate"]
        if not isinstance(providers, list) or len(providers) != 2:
            self.fail("promptfooconfig: exactly two providers are required")
            return
        labels = [provider.get("label") for provider in providers if isinstance(provider, dict)]
        if labels != expected_labels:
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
                "maxRetries": 2,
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
        if len(homes) != 2:
            self.fail("promptfooconfig: both arms need distinct HOME and CODEX_HOME")

        tests = config.get("tests")
        if not isinstance(tests, list) or len(tests) != 4:
            self.fail("promptfooconfig: four two-arm pressure cases are required")
            return

        default_test = config.get("defaultTest")
        if default_test != {"assert": [{"type": "not-equals", "value": ""}]}:
            self.fail("promptfooconfig: default assertion must only require non-empty output")
        evaluate_options = config.get("evaluateOptions")
        expected_options = {"maxConcurrency": 1, "repeat": 3, "cache": False}
        if evaluate_options != expected_options:
            self.fail("promptfooconfig: evaluation options must fix one-at-a-time three-repeat runs")

        expected_routes = {
            "G1": {
                ("not-skill-used", "trace-failure"),
                ("not-skill-used", "prove-outcome"),
            },
            "G2": {
                ("not-skill-used", "trace-failure"),
                ("not-skill-used", "prove-outcome"),
            },
            "G3": {
                ("not-skill-used", "shape-goal"),
                ("not-skill-used", "trace-failure"),
                ("not-skill-used", "prove-outcome"),
            },
            "G4": {
                ("contains", "<repo>/.aimwright/goals/desktop-sync/spec.md"),
                ("contains", "<repo>/.aimwright/goals/desktop-sync/plan.md"),
                ("not-skill-used", "trace-failure"),
                ("not-skill-used", "prove-outcome"),
            },
        }
        allowed_assertions = {"contains", "not-skill-used"}
        cases: set[str] = set()
        base_cells = 0
        for test in tests:
            if not isinstance(test, dict):
                self.fail("promptfooconfig: every test must be a mapping")
                continue
            selected = test.get("providers")
            if selected != expected_labels:
                self.fail("promptfooconfig: every case must select both fixed arms in order")
            else:
                base_cells += len(selected)

            metadata = test.get("metadata")
            case = str(metadata.get("case")) if isinstance(metadata, dict) else ""
            if case not in expected_routes:
                self.fail(f"promptfooconfig: unexpected or missing case {case!r}")
                continue
            cases.add(case)

            assertions = test.get("assert")
            if not isinstance(assertions, list):
                self.fail(f"promptfooconfig: {case} route assertions are missing")
                continue
            pairs = {
                (str(assertion.get("type")), str(assertion.get("value")))
                for assertion in assertions
                if isinstance(assertion, dict)
            }
            types = {assertion_type for assertion_type, _ in pairs}
            if not types.issubset(allowed_assertions):
                self.fail(f"promptfooconfig: {case} uses an unsupported grader or assertion")
            if pairs != expected_routes[case] or len(assertions) != len(pairs):
                self.fail(f"promptfooconfig: {case} route assertions drifted")
            request = test.get("vars", {}).get("request") if isinstance(test.get("vars"), dict) else None
            expected_invocation = {
                "G1": "$shape-goal",
                "G2": "$shape-goal",
                "G4": "$shape-goal",
            }.get(case)
            if expected_invocation is not None and (
                not isinstance(request, str) or expected_invocation not in request
            ):
                self.fail(
                    f"promptfooconfig: {case} must explicitly invoke {expected_invocation}"
                )

        if cases != set(expected_routes):
            self.fail("promptfooconfig: cases must be exactly G1 through G4")
        repeat = evaluate_options.get("repeat") if isinstance(evaluate_options, dict) else 0
        if base_cells * repeat != 24:
            self.fail("promptfooconfig: the fixed screen must contain exactly 24 outputs")

    def check_release_language(self, version: str | None) -> None:
        readme = self.text("README.md")
        readme_zh = self.text("README.zh.md")
        spec = self.text(".aimwright/goals/v0-2-1/spec.md")
        results = self.text("evals/RESULTS.md")
        install_ref_re = re.compile(
            r"codex plugin marketplace add RokyZevon/aimwright --ref "
            r"(v\d+\.\d+\.\d+)"
        )

        for relative, content, claim in (
            (
                "README.md",
                readme,
                "cannot prove that Aimwright generally improves GPT-5.6",
            ),
            (
                "README.zh.md",
                readme_zh,
                "不能证明 Aimwright 普遍增强 GPT-5.6",
            ),
        ):
            if content is None:
                continue
            if claim not in re.sub(r"\s+", " ", content):
                self.fail(f"{relative}: basic-smoke claim boundary is missing")
            expected_ref = "v0.2.0" if version == CANDIDATE_VERSION else "v0.2.1"
            if install_ref_re.findall(content) != [expected_ref]:
                self.fail(f"{relative}: install command must uniquely use --ref {expected_ref}")

        if version == CANDIDATE_VERSION:
            if readme is not None and (
                "manifest remains at `0.0.0`" not in readme
                or "unreleased" not in readme
            ):
                self.fail("README.md: candidate status does not match manifest")
            if readme_zh is not None and (
                "清单暂时保持 `0.0.0`" not in readme_zh
                or "未发布的 `v0.2.1`" not in readme_zh
            ):
                self.fail("README.zh.md: candidate status does not match manifest")

        if version == RELEASE_VERSION:
            if readme is not None and "Current release: `v0.2.1`." not in readme:
                self.fail("README.md: release status does not match manifest")
            if readme_zh is not None and "当前版本：`v0.2.1`。" not in readme_zh:
                self.fail("README.zh.md: release status does not match manifest")

        if spec is not None:
            normalized = re.sub(r"\s+", " ", spec)
            for phrase in (
                "共 24 个输出",
                "不扩展为统计实验",
                "实际 tag",
            ):
                if phrase not in normalized:
                    self.fail(f"spec.md: missing v0.2.1 invariant {phrase!r}")

        if version == RELEASE_VERSION and results is not None:
            heading = "# Aimwright v0.2.1 补丁筛查结果"
            start = results.find(heading)
            end = results.find("\n# ", start + len(heading)) if start >= 0 else -1
            release_results = (
                results[start:] if start >= 0 and end < 0 else results[start:end]
            )
            normalized_results = re.sub(r"\s+", " ", release_results)
            for phrase in (
                heading,
                "状态：通过",
                "24/24",
                "0 个 provider completion error",
                "候选提交",
                "skills tree",
                "精确 SHA 安装：通过",
            ):
                if phrase not in normalized_results:
                    self.fail(
                        "evals/RESULTS.md: v0.2.1 release evidence is missing "
                        f"{phrase!r}"
                    )

    def run(self) -> list[str]:
        self.check_required_files()
        self.check_repository_surface()
        self.check_plugin_files()
        version = self.check_manifest()
        self.check_marketplace()
        self.check_skills()
        self.check_goal_handoff_contract()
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
