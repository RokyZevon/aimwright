#!/usr/bin/env python3
"""Validate the Aimwright marketplace and frozen runtime payload.

The official plugin-creator ``validate_plugin.py`` and skill-creator
``quick_validate.py`` use PyYAML. This checker uses the same parser and mirrors
the parts of those contracts that apply to Aimwright's deliberately small
runtime, then adds repository-specific packaging, legal, registry, promotion,
and release-version invariants. The official scripts remain a separate release
gate because this file does not vendor them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

import yaml

from capture_release_evidence import scan_evidence_tree, scan_public_payload
from release_evidence import (
    FIXED_EVIDENCE_PATHS,
    PROMOTION_EVIDENCE_FIELDS,
    STAGE_PATHS,
    validate_release_evidence,
)

EVAL_SCRIPTS = Path(__file__).resolve().parents[1] / "evals" / "scripts"
if str(EVAL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(EVAL_SCRIPTS))
import prompt_seal as prompt_seal_contract
import prompt_author as prompt_author_contract


PLUGIN_NAME = "aimwright"
PLUGIN_RELATIVE_PATH = f"./plugins/{PLUGIN_NAME}"
CANDIDATE_VERSION = "0.0.0"
RELEASE_VERSION = "0.1.0"
PROTOCOL_ID = "aimwright-v0.1.0-effectiveness-v1"
PROMOTION_PATH = Path("evals/promotion.json")
PROMPT_AUTHOR_EVIDENCE_PATH = Path("evals/prompt-author-execution")
DEVELOPMENT_SMOKE_ROOT = Path("evals/development-smokes")
DEVELOPMENT_SMOKE_REGISTRY = DEVELOPMENT_SMOKE_ROOT / "cases.json"
DEVELOPMENT_SMOKE_DRIVER = (
    DEVELOPMENT_SMOKE_ROOT / "scripts" / "development_smoke.py"
)
DEVELOPMENT_SEPARATION_CHECKER = (
    DEVELOPMENT_SMOKE_ROOT / "scripts" / "check_separation.py"
)
DEVELOPMENT_CI_COMMANDS = (
    "python evals/development-smokes/scripts/development_smoke.py validate",
    "python evals/development-smokes/scripts/check_separation.py",
    "python -m unittest discover -s evals/development-smokes -p 'test_*.py' -v",
)
CANDIDATE_README_STATUS = """> Current repository status: unreleased `0.0.0` candidate. The first tag will be
> `v0.1.0` only after the pre-registered three-arm effectiveness, safety, CI, and
> private-installation gates pass, followed by private pre-release validation of
> the exact promotion commit. No final release tag exists during those gates."""
RELEASE_README_STATUS = """> Current release: `0.1.0`. The annotated `v0.1.0` tag points to the version-only
> promotion commit that passed the effectiveness, safety, CI, and private-install
> gates described below. The evaluated runtime differs from the frozen `0.0.0`
> candidate only in plugin version metadata; scored evidence and release
> attestations remain on the private `release-evidence/v0.1.0` branch."""
SKILL_REGISTRY = {
    "shape-goal": frozenset({"references/plan-goal-bridge.md"}),
    "trace-failure": frozenset(),
    "prove-outcome": frozenset(),
}
EXPECTED_SKILLS = frozenset(SKILL_REGISTRY)
EXPECTED_PLUGIN_FILES = frozenset(
    {
        ".codex-plugin/plugin.json",
        "LICENSE",
        "NOTICE",
        *(
            f"skills/{skill}/SKILL.md"
            for skill in EXPECTED_SKILLS
        ),
        *(
            f"skills/{skill}/agents/openai.yaml"
            for skill in EXPECTED_SKILLS
        ),
        *(
            f"skills/{skill}/{relative_path}"
            for skill, paths in SKILL_REGISTRY.items()
            for relative_path in paths
        ),
    }
)
FROZEN_EVIDENCE_FILES = frozenset(
    {
        FIXED_EVIDENCE_PATHS["seed_ceremony"],
        FIXED_EVIDENCE_PATHS["freeze"],
        FIXED_EVIDENCE_PATHS["run_order"],
    }
)

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)"
    r"(?:-(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\."
    r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
SKILL_NAME_RE = re.compile(r"^[a-z0-9-]+$")
HEX_COLOR_RE = re.compile(r"^#[0-9A-F]{6}$", re.IGNORECASE)
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
FRONTMATTER_RE = re.compile(r"\A---\n(?P<body>.*?)\n---(?:\n|\Z)", re.DOTALL)
MARKDOWN_LINK_RE = re.compile(r"(?<!!)\[[^]]+\]\(([^)]+)\)")

OFFICIAL_MANIFEST_FIELDS = {
    "id",
    "name",
    "version",
    "description",
    "skills",
    "apps",
    "mcpServers",
    "interface",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
}
OFFICIAL_INTERFACE_FIELDS = {
    "displayName",
    "shortDescription",
    "longDescription",
    "developerName",
    "category",
    "capabilities",
    "websiteURL",
    "privacyPolicyURL",
    "termsOfServiceURL",
    "brandColor",
    "composerIcon",
    "logo",
    "logoDark",
    "screenshots",
    "defaultPrompt",
    "default_prompt",
}
OFFICIAL_SKILL_FIELDS = {"name", "description", "license", "allowed-tools", "metadata"}
REQUIRED_INTERFACE_STRINGS = {
    "displayName",
    "shortDescription",
    "longDescription",
    "developerName",
    "category",
}
REQUIRED_AGENT_FIELDS = {"display_name", "short_description", "default_prompt"}
PROMOTION_FIELDS = {
    "$schema",
    "schema_version",
    "candidate_version",
    "release_version",
    "candidate_commit",
    "candidate_runtime_sha256",
    "release_runtime_sha256",
    "evidence",
}
FORBIDDEN_MANIFEST_FIELDS = {"hooks", "mcpServers", "apps"}
FORBIDDEN_RUNTIME_NAMES = {"hooks", "hooks.json", ".mcp.json", ".app.json", "scripts"}
SCRIPT_SUFFIXES = {
    ".bash",
    ".cjs",
    ".js",
    ".lua",
    ".mjs",
    ".pl",
    ".ps1",
    ".py",
    ".rb",
    ".sh",
    ".ts",
    ".tsx",
    ".zsh",
}
PACKAGED_ROOT_ENTRIES = {".codex-plugin", "skills", "LICENSE", "NOTICE"}
ACKNOWLEDGEMENT_TERMS = ("obra/superpowers", "Jesse Vincent", "Prime Radiant")
MIT_LICENSE_SHA256 = "cdb3f4a4d46f8d0799f439fc4e219f89843951926a231231d462fb5c2b1f29c0"
PLACEHOLDER = "[TO" + "DO:"


class Validator:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.plugin = self.root / "plugins" / PLUGIN_NAME
        self.skills = self.plugin / "skills"
        self.errors: list[str] = []
        self.manifest: dict[str, Any] | None = None
        self.marketplace: dict[str, Any] | None = None

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def relative(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return str(path)

    def read_text(self, path: Path) -> str | None:
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            self.fail(f"{self.relative(path)}: unreadable UTF-8 text: {exc}")
            return None

    def read_bytes(self, path: Path) -> bytes | None:
        try:
            return path.read_bytes()
        except OSError as exc:
            self.fail(f"{self.relative(path)}: unreadable file: {exc}")
            return None

    def load_json(self, path: Path) -> dict[str, Any] | None:
        text = self.read_text(path)
        if text is None:
            return None
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            self.fail(f"{self.relative(path)}: invalid JSON: {exc}")
            return None
        if not isinstance(value, dict):
            self.fail(f"{self.relative(path)}: top level must be an object")
            return None
        return value

    def load_yaml_mapping(self, text: str, path: Path, label: str) -> dict[str, Any] | None:
        try:
            value = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            self.fail(f"{self.relative(path)}: invalid YAML for {label}: {exc}")
            return None
        if not isinstance(value, dict):
            self.fail(f"{self.relative(path)}: {label} must be a YAML mapping")
            return None
        return value

    def reject_unknown_fields(
        self,
        value: dict[str, Any],
        allowed: set[str],
        label: str,
    ) -> None:
        for field in sorted(set(value) - allowed):
            self.fail(f"{label}.{field} is not accepted")

    def require_string(self, value: dict[str, Any], key: str, label: str) -> str | None:
        candidate = value.get(key)
        if not isinstance(candidate, str) or not candidate.strip():
            self.fail(f"{label}.{key} must be a non-empty string")
            return None
        return candidate

    def validate(self) -> list[str]:
        self.manifest = self.load_json(self.plugin / ".codex-plugin" / "plugin.json")
        self.marketplace = self.load_json(
            self.root / ".agents" / "plugins" / "marketplace.json"
        )

        if self.manifest is not None:
            self.validate_official_plugin_contract(self.manifest)
            self.validate_project_manifest_contract(self.manifest)
        if self.marketplace is not None:
            self.validate_marketplace(self.marketplace)

        self.validate_skill_registry()
        self.validate_legal_files()
        self.validate_version_consistency()
        self.validate_prompt_seal_lifecycle()
        self.validate_packaged_runtime()
        self.validate_development_smoke_ci()
        self.validate_repository_hygiene()
        self.validate_development_smokes()
        self.errors.extend(scan_public_payload(self.root))
        self.errors.extend(scan_evidence_tree(self.root))
        return self.errors

    def validate_development_smokes(self) -> None:
        """Run the tuning registry and formal-separation checks fail closed."""

        commands = (
            (
                "development-smoke registry",
                [
                    sys.executable,
                    "-B",
                    str(self.root / DEVELOPMENT_SMOKE_DRIVER),
                    "--registry",
                    str(self.root / DEVELOPMENT_SMOKE_REGISTRY),
                    "validate",
                ],
            ),
            (
                "development/formal separation",
                [
                    sys.executable,
                    "-B",
                    str(self.root / DEVELOPMENT_SEPARATION_CHECKER),
                    "--development-registry",
                    str(self.root / DEVELOPMENT_SMOKE_REGISTRY),
                    "--formal-registry",
                    str(self.root / "evals" / "core-cases.json"),
                    "--formal-registry",
                    str(self.root / "evals" / "trigger-cases.json"),
                ],
            ),
        )
        for label, command in commands:
            try:
                completed = subprocess.run(
                    command,
                    cwd=self.root,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    check=False,
                )
            except OSError as exc:
                self.fail(f"{label} could not run: {exc}")
                continue
            if completed.returncode != 0:
                detail = "\n".join(
                    part.strip()
                    for part in (completed.stderr, completed.stdout)
                    if part.strip()
                )
                self.fail(
                    f"{label} failed closed with exit {completed.returncode}"
                    + (f":\n{detail}" if detail else "")
                )

    def validate_development_smoke_ci(self) -> None:
        path = self.root / ".github" / "workflows" / "validate.yml"
        text = self.read_text(path)
        if text is None:
            return
        workflow = self.load_yaml_mapping(text, path, "validation workflow")
        jobs = workflow.get("jobs") if workflow is not None else None
        repository = jobs.get("repository") if isinstance(jobs, dict) else None
        steps = repository.get("steps") if isinstance(repository, dict) else None
        if not isinstance(repository, dict) or repository.get("if") is not None:
            self.fail("validation workflow repository job must run unconditionally")
            return
        if not isinstance(steps, list):
            self.fail("validation workflow repository job must contain steps")
            return
        matches = [
            step
            for step in steps
            if isinstance(step, dict)
            and step.get("name") == "development-smoke-no-model-validation"
        ]
        if len(matches) != 1:
            self.fail(
                "validation workflow must contain exactly one "
                "development-smoke-no-model-validation step"
            )
            return
        step = matches[0]
        if (
            step.get("if") is not None
            or step.get("continue-on-error") is not None
            or step.get("shell") != "bash"
            or not isinstance(step.get("run"), str)
        ):
            self.fail(
                "development-smoke-no-model-validation must be an unconditional "
                "fail-closed bash step"
            )
            return
        observed = tuple(
            line.strip()
            for line in step["run"].splitlines()
            if line.strip().startswith("python ")
        )
        if observed != DEVELOPMENT_CI_COMMANDS:
            self.fail(
                "development-smoke-no-model-validation commands drifted from "
                "registry, separation, and full no-model tests"
            )

    def validate_prompt_seal_lifecycle(self) -> None:
        """Replay the local half of a frozen runtime-lock -> prompt-seal proof."""

        freeze_path = self.root / "evals" / "freeze.json"
        if not freeze_path.exists():
            return
        freeze = self.load_json(freeze_path)
        if freeze is None:
            return
        record = freeze.get("prompt_seal")
        try:
            prompt_seal_contract.verify_local_record(self.root, record)
        except prompt_seal_contract.PromptSealError as exc:
            self.fail(f"evals/freeze.json.prompt_seal: {exc}")
            return
        repositories = freeze.get("repositories")
        aimwright = (
            repositories.get("aimwright")
            if isinstance(repositories, dict)
            else None
        )
        if (
            not isinstance(record, dict)
            or not isinstance(aimwright, dict)
            or record.get("prompt_seal_commit") != aimwright.get("commit")
        ):
            self.fail(
                "evals/freeze.json.prompt_seal_commit must equal the frozen "
                "Aimwright candidate commit"
            )

    def validate_official_plugin_contract(self, manifest: dict[str, Any]) -> None:
        """Mirror the applicable official plugin ingestion checks."""
        unknown = sorted(set(manifest) - OFFICIAL_MANIFEST_FIELDS)
        for field in unknown:
            self.fail(
                f"plugin.json field `{field}` is not accepted by the official plugin contract"
            )
        self.reject_placeholders(manifest, "plugin.json")

        name = self.require_string(manifest, "name", "plugin.json")
        version = self.require_string(manifest, "version", "plugin.json")
        self.require_string(manifest, "description", "plugin.json")
        if version is not None and SEMVER_RE.fullmatch(version) is None:
            self.fail("plugin.json.version must be strict semantic versioning")
        if name is not None and name != self.plugin.name:
            self.fail("plugin.json.name must match the packaged plugin directory")

        identifier = manifest.get("id")
        if identifier is not None and (
            not isinstance(identifier, str) or not identifier.strip()
        ):
            self.fail("plugin.json.id must be a non-empty string when present")

        author = manifest.get("author")
        if not isinstance(author, dict):
            self.fail("plugin.json.author must be an object")
        else:
            for field in sorted(set(author) - {"name", "email", "url"}):
                self.fail(f"plugin.json.author.{field} is not accepted")
            self.require_string(author, "name", "plugin.json.author")
            for field in ("email",):
                if field in author:
                    self.require_string(author, field, "plugin.json.author")
            if "url" in author:
                self.validate_https_url(author["url"], "plugin.json.author.url")

        skills_path = manifest.get("skills")
        if self.normalize_contract_path(skills_path) != "skills":
            self.fail("plugin.json.skills must resolve to `skills`")
        else:
            self.validate_confined_path(
                self.plugin, skills_path, "plugin.json.skills", require_directory=True
            )

        interface = manifest.get("interface")
        if not isinstance(interface, dict):
            self.fail("plugin.json.interface must be an object")
            return
        for field in sorted(set(interface) - OFFICIAL_INTERFACE_FIELDS):
            self.fail(f"plugin.json.interface.{field} is not accepted")
        for field in sorted(REQUIRED_INTERFACE_STRINGS):
            self.require_string(interface, field, "plugin.json.interface")

        if "defaultPrompt" not in interface and "default_prompt" not in interface:
            self.fail("plugin.json.interface must declare defaultPrompt or default_prompt")
        capabilities = interface.get("capabilities")
        if not isinstance(capabilities, list) or not all(
            isinstance(item, str) and item.strip() for item in capabilities
        ):
            self.fail("plugin.json.interface.capabilities must be an array of strings")
        for field in ("websiteURL", "privacyPolicyURL", "termsOfServiceURL"):
            if field in interface:
                self.validate_https_url(interface[field], f"plugin.json.interface.{field}")
        color = interface.get("brandColor")
        if color is not None and (
            not isinstance(color, str) or HEX_COLOR_RE.fullmatch(color) is None
        ):
            self.fail("plugin.json.interface.brandColor must use #RRGGBB")
        for field in ("composerIcon", "logo", "logoDark"):
            if field in interface:
                self.validate_confined_path(
                    self.plugin,
                    interface[field],
                    f"plugin.json.interface.{field}",
                    require_file=True,
                )
        screenshots = interface.get("screenshots", [])
        if not isinstance(screenshots, list):
            self.fail("plugin.json.interface.screenshots must be an array")
        else:
            for index, path in enumerate(screenshots):
                self.validate_confined_path(
                    self.plugin,
                    path,
                    f"plugin.json.interface.screenshots[{index}]",
                    require_file=True,
                )

    def validate_project_manifest_contract(self, manifest: dict[str, Any]) -> None:
        if manifest.get("name") != PLUGIN_NAME:
            self.fail(f"plugin.json.name must be {PLUGIN_NAME}")
        if manifest.get("license") != "MIT":
            self.fail("plugin.json.license must be MIT")
        canonical_repository = "https://github.com/RokyZevon/aimwright"
        if manifest.get("repository") != canonical_repository:
            self.fail("plugin.json.repository is not the canonical Aimwright URL")
        if manifest.get("homepage") != canonical_repository:
            self.fail("plugin.json.homepage is not the canonical Aimwright URL")
        for field in FORBIDDEN_MANIFEST_FIELDS:
            if field in manifest:
                self.fail(f"plugin.json must not declare forbidden runtime field `{field}`")

        interface = manifest.get("interface")
        if not isinstance(interface, dict):
            return
        prompts = interface.get("defaultPrompt")
        if not isinstance(prompts, list) or not 1 <= len(prompts) <= 3 or not all(
            isinstance(prompt, str) and 1 <= len(prompt.strip()) <= 128
            for prompt in prompts
        ):
            self.fail("plugin.json.interface.defaultPrompt must contain 1-3 short strings")

    def validate_marketplace(self, marketplace: dict[str, Any]) -> None:
        self.reject_unknown_fields(
            marketplace, {"name", "interface", "plugins"}, "marketplace"
        )
        if marketplace.get("name") != PLUGIN_NAME:
            self.fail(f"marketplace.name must be {PLUGIN_NAME}")
        interface = marketplace.get("interface")
        manifest_interface = self.manifest.get("interface") if self.manifest else None
        if not isinstance(interface, dict):
            self.fail("marketplace.interface must be an object")
        else:
            self.reject_unknown_fields(
                interface, {"displayName"}, "marketplace.interface"
            )
            if not isinstance(interface.get("displayName"), str) or not interface[
                "displayName"
            ].strip():
                self.fail("marketplace.interface.displayName must be a non-empty string")
            elif isinstance(manifest_interface, dict) and interface.get(
                "displayName"
            ) != manifest_interface.get("displayName"):
                self.fail("marketplace and plugin display names must match")

        plugins = marketplace.get("plugins")
        if not isinstance(plugins, list):
            self.fail("marketplace.plugins must be an array")
            return
        if not all(isinstance(entry, dict) for entry in plugins):
            self.fail("marketplace plugin entries must be objects")
        entries = [
            entry
            for entry in plugins
            if isinstance(entry, dict) and entry.get("name") == PLUGIN_NAME
        ]
        if len(entries) != 1:
            self.fail("marketplace must contain exactly one Aimwright entry")
            return
        if len(plugins) != 1:
            self.fail("Aimwright's repository marketplace must contain only Aimwright")

        entry = entries[0]
        self.reject_unknown_fields(
            entry, {"name", "source", "policy", "category"}, "marketplace.plugins[0]"
        )
        if entry.get("source") != {"source": "local", "path": PLUGIN_RELATIVE_PATH}:
            self.fail(
                f"marketplace source must be local path {PLUGIN_RELATIVE_PATH}"
            )
        source = entry.get("source")
        if isinstance(source, dict):
            self.validate_confined_path(
                self.root,
                source.get("path"),
                "marketplace source.path",
                require_directory=True,
                expected=self.plugin,
            )
        if entry.get("policy") != {
            "installation": "AVAILABLE",
            "authentication": "ON_INSTALL",
        }:
            self.fail("marketplace policy must remain AVAILABLE/ON_INSTALL")
        if entry.get("category") != "Developer Tools":
            self.fail("marketplace category must be Developer Tools")
        if self.manifest is not None and entry.get("name") != self.manifest.get("name"):
            self.fail("marketplace and plugin names must match")

    def validate_skill_registry(self) -> None:
        if not self.skills.is_dir():
            self.fail("plugins/aimwright/skills: required skill registry is missing")
            return
        actual_directories = {
            path.name for path in self.skills.iterdir() if path.is_dir()
        }
        loose_entries = [
            path.name for path in self.skills.iterdir() if not path.is_dir()
        ]
        if actual_directories != EXPECTED_SKILLS:
            self.fail(
                "skill registry mismatch: expected "
                f"{sorted(EXPECTED_SKILLS)}, got {sorted(actual_directories)}"
            )
        if loose_entries:
            self.fail(f"skill registry contains loose files: {sorted(loose_entries)}")

        for name in sorted(EXPECTED_SKILLS):
            skill_root = self.skills / name
            if not skill_root.is_dir():
                continue
            self.validate_official_skill_contract(skill_root, name)
            self.validate_agent_metadata(skill_root, name)
            for relative_path in SKILL_REGISTRY[name]:
                required_path = skill_root / relative_path
                if not required_path.is_file():
                    self.fail(
                        f"{self.relative(required_path)}: required registry file is missing"
                    )

    def validate_official_skill_contract(self, skill_root: Path, expected_name: str) -> None:
        """Mirror quick_validate.py and applicable plugin skill checks."""
        skill_path = skill_root / "SKILL.md"
        text = self.read_text(skill_path)
        if text is None:
            return
        match = FRONTMATTER_RE.match(text)
        if match is None:
            self.fail(f"{self.relative(skill_path)}: invalid YAML frontmatter format")
            return
        frontmatter = self.load_yaml_mapping(
            match.group("body"), skill_path, "skill frontmatter"
        )
        if frontmatter is None:
            return
        unknown = sorted(set(frontmatter) - OFFICIAL_SKILL_FIELDS)
        if unknown:
            self.fail(
                f"{self.relative(skill_path)}: unexpected official frontmatter keys "
                f"{unknown}"
            )
        project_unknown = sorted(set(frontmatter) - {"name", "description"})
        if project_unknown:
            self.fail(
                f"{self.relative(skill_path)}: Aimwright skills may only declare "
                "name and description"
            )

        name = frontmatter.get("name")
        description = frontmatter.get("description")
        if not isinstance(name, str) or not name.strip():
            self.fail(f"{self.relative(skill_path)}: name must be a non-empty string")
        else:
            if SKILL_NAME_RE.fullmatch(name) is None:
                self.fail(f"{self.relative(skill_path)}: name must be lowercase hyphen-case")
            if name.startswith("-") or name.endswith("-") or "--" in name:
                self.fail(
                    f"{self.relative(skill_path)}: name cannot start/end with a "
                    "hyphen or contain --"
                )
            if len(name) > 64:
                self.fail(f"{self.relative(skill_path)}: name exceeds 64 characters")
            if name != expected_name:
                self.fail(
                    f"{self.relative(skill_path)}: frontmatter name must match "
                    f"directory {expected_name}"
                )
        if not isinstance(description, str) or not description.strip():
            self.fail(f"{self.relative(skill_path)}: description must be a non-empty string")
        else:
            if "<" in description or ">" in description:
                self.fail(f"{self.relative(skill_path)}: description contains angle brackets")
            if not 80 <= len(description) <= 1024:
                self.fail(
                    f"{self.relative(skill_path)}: description must be 80-1024 characters"
                )
        if PLACEHOLDER in text:
            self.fail(f"{self.relative(skill_path)}: contains an unresolved placeholder")
        if not text[match.end() :].strip():
            self.fail(f"{self.relative(skill_path)}: instruction body is empty")
        self.validate_markdown_links(skill_root, skill_path, text)

    def validate_agent_metadata(self, skill_root: Path, skill_name: str) -> None:
        path = skill_root / "agents" / "openai.yaml"
        text = self.read_text(path)
        if text is None:
            return
        payload = self.load_yaml_mapping(text, path, "agent metadata")
        if payload is None:
            return
        self.reject_unknown_fields(payload, {"interface"}, f"{self.relative(path)}")
        fields = payload.get("interface")
        if not isinstance(fields, dict):
            self.fail(f"{self.relative(path)}: interface must be a YAML mapping")
            return
        if set(fields) != REQUIRED_AGENT_FIELDS:
            self.fail(
                f"{self.relative(path)}: interface must contain exactly "
                f"{sorted(REQUIRED_AGENT_FIELDS)}"
            )
        for field in sorted(REQUIRED_AGENT_FIELDS):
            value = fields.get(field)
            if not isinstance(value, str) or not value.strip():
                self.fail(f"{self.relative(path)}: interface.{field} must be non-empty")
        short_description = fields.get("short_description")
        if isinstance(short_description, str) and not 25 <= len(short_description) <= 64:
            self.fail(
                f"{self.relative(path)}: short_description must be 25-64 characters"
            )
        default_prompt = fields.get("default_prompt")
        if isinstance(default_prompt, str) and f"${skill_name}" not in default_prompt:
            self.fail(
                f"{self.relative(path)}: default_prompt must explicitly name ${skill_name}"
            )

    def validate_legal_files(self) -> None:
        root_license = self.read_bytes(self.root / "LICENSE")
        plugin_license = self.read_bytes(self.plugin / "LICENSE")
        if root_license is not None and hashlib.sha256(root_license).hexdigest() != (
            MIT_LICENSE_SHA256
        ):
            self.fail("LICENSE: content does not match the canonical project MIT license")
        if (
            root_license is not None
            and plugin_license is not None
            and root_license != plugin_license
        ):
            self.fail("packaged LICENSE must be byte-identical to the repository LICENSE")

        for path in (self.root / "NOTICE", self.plugin / "NOTICE"):
            notice = self.read_text(path)
            if notice is None:
                continue
            for term in ACKNOWLEDGEMENT_TERMS:
                if term not in notice:
                    self.fail(f"{self.relative(path)}: missing acknowledgement of {term}")
            lowered = notice.lower()
            if "not affiliated with or endorsed" not in lowered:
                self.fail(
                    f"{self.relative(path)}: must disclaim affiliation and endorsement"
                )

    def validate_version_consistency(self) -> None:
        manifest_version = self.manifest.get("version") if self.manifest else None
        protocol = self.load_json(self.root / "evals" / "protocol-v1.json")
        protocol_version = protocol.get("candidate_version") if protocol else None
        protocol_id = protocol.get("protocol_id") if protocol else None
        if protocol_version != CANDIDATE_VERSION:
            self.fail(
                "evals/protocol-v1.json candidate_version must remain frozen at "
                f"{CANDIDATE_VERSION}"
            )
        if protocol_id != PROTOCOL_ID:
            self.fail(f"evals/protocol-v1.json protocol_id must remain {PROTOCOL_ID}")
        if not isinstance(manifest_version, str):
            return

        readme_path = self.root / "README.md"
        spec_path = (
            self.root / ".aimwright" / "goals" / "first-release" / "spec.md"
        )
        readme = self.read_text(readme_path)
        spec = self.read_text(spec_path)
        if spec is not None:
            if (
                f"Status: frozen product contract for the `{CANDIDATE_VERSION}` candidate"
                not in spec
            ):
                self.fail(
                    f"{self.relative(spec_path)}: frozen candidate status must remain "
                    f"{CANDIDATE_VERSION}"
                )
            if f"Target release: `v{RELEASE_VERSION}`" not in spec:
                self.fail(
                    f"{self.relative(spec_path)}: first release target must remain "
                    f"v{RELEASE_VERSION}"
                )

        promotion_path = self.root / PROMOTION_PATH
        if manifest_version == CANDIDATE_VERSION:
            if readme is not None and (
                f"unreleased `{CANDIDATE_VERSION}` candidate" not in readme
                or f"`v{RELEASE_VERSION}` only after" not in readme
            ):
                self.fail(
                    f"{self.relative(readme_path)}: candidate status must remain "
                    f"{CANDIDATE_VERSION} targeting v{RELEASE_VERSION}"
                )
            if promotion_path.exists():
                self.fail(
                    f"{self.relative(promotion_path)}: must not exist before promotion"
                )
            return

        if manifest_version == RELEASE_VERSION:
            if readme is not None and f"Current release: `{RELEASE_VERSION}`" not in readme:
                self.fail(
                    f"{self.relative(readme_path)}: release status must name "
                    f"{RELEASE_VERSION}"
                )
            self.validate_promotion(promotion_path)
            return

        self.fail(
            f"plugin.json.version must be candidate {CANDIDATE_VERSION} or release "
            f"{RELEASE_VERSION}"
        )

    def validate_promotion(self, path: Path) -> None:
        record = self.load_json(path)
        if record is None:
            return
        self.reject_unknown_fields(record, PROMOTION_FIELDS, "evals/promotion.json")
        missing = sorted(PROMOTION_FIELDS - set(record))
        if missing:
            self.fail(f"evals/promotion.json: missing fields {missing}")
        if record.get("$schema") != "./schemas/promotion.schema.json":
            self.fail(
                "evals/promotion.json.$schema must be ./schemas/promotion.schema.json"
            )
        if record.get("schema_version") != 1:
            self.fail("evals/promotion.json.schema_version must be 1")
        if record.get("candidate_version") != CANDIDATE_VERSION:
            self.fail(
                "evals/promotion.json.candidate_version must identify the frozen "
                f"{CANDIDATE_VERSION} candidate"
            )
        if record.get("release_version") != RELEASE_VERSION:
            self.fail(
                f"evals/promotion.json.release_version must be {RELEASE_VERSION}"
            )

        candidate_commit = record.get("candidate_commit")
        candidate_hash = record.get("candidate_runtime_sha256")
        release_hash = record.get("release_runtime_sha256")
        if not isinstance(candidate_commit, str) or COMMIT_RE.fullmatch(
            candidate_commit
        ) is None:
            self.fail("evals/promotion.json.candidate_commit must be a full Git SHA-1")
            return
        for field, value in (
            ("candidate_runtime_sha256", candidate_hash),
            ("release_runtime_sha256", release_hash),
        ):
            if not isinstance(value, str) or SHA256_RE.fullmatch(value) is None:
                self.fail(f"evals/promotion.json.{field} must be a lowercase SHA-256")
                return

        self.validate_promotion_references(record.get("evidence"))

        promotion_commit = self.git_text(
            "log",
            "--diff-filter=A",
            "-1",
            "--format=%H",
            "--",
            PROMOTION_PATH.as_posix(),
        )
        if promotion_commit is None or COMMIT_RE.fullmatch(promotion_commit) is None:
            self.fail("unable to derive the promotion commit from Git history")
            return
        promotion_parents = self.git_text(
            "rev-list", "--parents", "-n", "1", promotion_commit
        )
        parent_fields = promotion_parents.split() if promotion_parents is not None else []
        if len(parent_fields) != 2 or parent_fields[1] != candidate_commit:
            self.fail(
                "promotion commit must be a direct single-parent child of candidate_commit"
            )
            return

        changed_paths = self.git_text(
            "diff-tree",
            "--no-commit-id",
            "--name-only",
            "-r",
            promotion_commit,
        )
        expected_promotion_paths = {
            "README.md",
            "evals/promotion.json",
            "plugins/aimwright/.codex-plugin/plugin.json",
        }
        if changed_paths is not None and set(changed_paths.splitlines()) != expected_promotion_paths:
            self.fail(
                "promotion commit must change exactly README.md, evals/promotion.json, "
                "and plugin.json version metadata"
            )

        candidate_readme = self.git_bytes("show", f"{candidate_commit}:README.md")
        promotion_readme = self.git_bytes("show", f"{promotion_commit}:README.md")
        candidate_status = CANDIDATE_README_STATUS.encode("utf-8")
        release_status = RELEASE_README_STATUS.encode("utf-8")
        if candidate_readme is not None and promotion_readme is not None:
            if candidate_readme.count(candidate_status) != 1:
                self.fail(
                    "candidate README must contain exactly one frozen release-status block"
                )
            else:
                expected_readme = candidate_readme.replace(
                    candidate_status, release_status, 1
                )
                if promotion_readme != expected_readme:
                    self.fail(
                        "promotion README may change only the deterministic release-status block"
                    )
                current_readme = self.read_bytes(self.root / "README.md")
                if current_readme is not None and current_readme != promotion_readme:
                    self.fail("current README differs from the committed promotion README")

        committed_record = self.git_bytes(
            "show", f"{promotion_commit}:{PROMOTION_PATH.as_posix()}"
        )
        current_record = self.read_bytes(path)
        if (
            committed_record is not None
            and current_record is not None
            and committed_record != current_record
        ):
            self.fail("evals/promotion.json must match its committed promotion record")

        candidate_entries = self.git_runtime_entries(candidate_commit)
        promotion_entries = self.git_runtime_entries(promotion_commit)
        parent_entries = self.git_runtime_entries(f"{promotion_commit}^")
        current_entries = self.filesystem_runtime_entries()
        if any(
            entries is None
            for entries in (
                candidate_entries,
                promotion_entries,
                parent_entries,
                current_entries,
            )
        ):
            return
        assert candidate_entries is not None
        assert promotion_entries is not None
        assert parent_entries is not None
        assert current_entries is not None

        actual_candidate_hash = self.hash_runtime_entries(candidate_entries)
        actual_parent_hash = self.hash_runtime_entries(parent_entries)
        actual_promotion_hash = self.hash_runtime_entries(promotion_entries)
        actual_current_hash = self.hash_runtime_entries(current_entries)
        normalized_release_hash = self.hash_runtime_entries(
            current_entries, version_override=CANDIDATE_VERSION
        )
        if candidate_hash != actual_candidate_hash:
            self.fail("promotion candidate_runtime_sha256 does not match candidate_commit")
        if actual_parent_hash != actual_candidate_hash:
            self.fail("promotion parent runtime differs from the evaluated candidate runtime")
        if release_hash != actual_promotion_hash:
            self.fail("promotion release_runtime_sha256 does not match the promotion commit")
        if actual_current_hash != actual_promotion_hash:
            self.fail("current runtime differs from the committed promotion runtime")
        if normalized_release_hash != actual_candidate_hash:
            self.fail(
                "promoted runtime differs from the candidate beyond plugin.json.version"
            )

        head = self.git_text("rev-parse", "HEAD")
        if head == promotion_commit:
            promotion_tree = self.git_text("ls-tree", "-r", "--name-only", promotion_commit)
            tree_paths = set(promotion_tree.splitlines()) if promotion_tree is not None else set()
            forbidden = sorted(
                relative
                for relative in tree_paths
                if relative in FROZEN_EVIDENCE_FILES
                or relative.startswith(
                    (
                        "evals/release-evidence/",
                        "evals/pre-release-evidence/",
                        "evals/post-release-evidence/",
                    )
                )
            )
            if forbidden:
                self.fail(f"promotion/main/tag tree contains private evidence: {forbidden}")
            return
        if head is None or not self.git_is_ancestor(promotion_commit, head):
            self.fail("release evidence HEAD must descend from the promotion commit")
            return

        first_parent_chain = self.git_text(
            "rev-list", "--first-parent", "--reverse", f"{promotion_commit}..{head}"
        )
        integration_commit = (
            first_parent_chain.splitlines()[0]
            if first_parent_chain is not None and first_parent_chain.splitlines()
            else None
        )
        integration_parents = (
            self.git_text("rev-list", "--parents", "-n", "1", integration_commit)
            if integration_commit is not None
            else None
        )
        integration_fields = (
            integration_parents.split() if integration_parents is not None else []
        )
        if (
            len(integration_fields) != 3
            or integration_fields[1] != promotion_commit
        ):
            self.fail(
                "private evidence must enter through one two-parent integration merge "
                "whose first parent is the promotion commit"
            )
            return
        evidence_commit = integration_fields[2]
        if not self.git_is_ancestor(candidate_commit, evidence_commit):
            self.fail("evidence merge parent must descend from candidate_commit")

        evidence_paths = self.git_text(
            "diff", "--name-only", candidate_commit, evidence_commit
        )
        if evidence_paths is not None:
            forbidden_evidence = sorted(
                relative
                for relative in evidence_paths.splitlines()
                if relative not in FROZEN_EVIDENCE_FILES
                and not relative.startswith("evals/release-evidence/")
            )
            if forbidden_evidence:
                self.fail(
                    "evidence parent may contain only ceremony/freeze/order/release evidence; "
                    f"forbidden paths: {forbidden_evidence}"
                )
        integration_paths = self.git_text(
            "diff", "--name-only", promotion_commit, integration_commit
        )
        if integration_paths is not None:
            forbidden_integration = sorted(
                relative
                for relative in integration_paths.splitlines()
                if relative not in FROZEN_EVIDENCE_FILES
                and not relative.startswith("evals/release-evidence/")
            )
            if forbidden_integration:
                self.fail(
                    "evidence integration merge changed public/runtime paths: "
                    f"{forbidden_integration}"
                )
        later_paths = self.git_text(
            "diff", "--name-only", integration_commit, head
        )
        if later_paths is not None:
            forbidden_later = sorted(
                relative
                for relative in later_paths.splitlines()
                if not relative.startswith(
                    ("evals/pre-release-evidence/", "evals/post-release-evidence/")
                )
            )
            if forbidden_later:
                self.fail(
                    "post-integration commits may contain only pre/post release "
                    f"attestations; forbidden paths: {forbidden_later}"
                )

        evidence_entries = self.git_runtime_entries(evidence_commit)
        integration_entries = self.git_runtime_entries(integration_commit)
        if evidence_entries is None or integration_entries is None:
            return
        if self.hash_runtime_entries(evidence_entries) != actual_candidate_hash:
            self.fail("evidence parent runtime differs from the evaluated candidate")
        if self.hash_runtime_entries(integration_entries) != actual_promotion_hash:
            self.fail("evidence integration runtime differs from the promotion commit")

        installed_payload_hash = self.hash_installed_plugin_entries(candidate_entries)
        for error in validate_release_evidence(
            self.root,
            record.get("evidence"),
            promotion_commit=promotion_commit,
            candidate_commit=candidate_commit,
            expected_installed_payload_sha256=installed_payload_hash,
            evidence_commit=evidence_commit,
        ):
            self.fail(error)

    def validate_promotion_references(self, raw: Any) -> None:
        if not isinstance(raw, dict):
            self.fail("evals/promotion.json.evidence must be an object")
            return
        missing = sorted(PROMOTION_EVIDENCE_FIELDS - set(raw))
        extra = sorted(set(raw) - PROMOTION_EVIDENCE_FIELDS)
        if missing:
            self.fail(f"evals/promotion.json.evidence: missing fields {missing}")
        if extra:
            self.fail(f"evals/promotion.json.evidence: fields are not accepted {extra}")

        def artifact_ref(value: Any, expected_path: str, label: str) -> None:
            if not isinstance(value, dict) or set(value) != {"path", "sha256"}:
                self.fail(f"{label} must contain exactly path and sha256")
                return
            if value.get("path") != expected_path:
                self.fail(f"{label}.path must be {expected_path}")
            digest = value.get("sha256")
            if not isinstance(digest, str) or SHA256_RE.fullmatch(digest) is None:
                self.fail(f"{label}.sha256 must be a lowercase SHA-256")

        for field, expected_path in FIXED_EVIDENCE_PATHS.items():
            artifact_ref(
                raw.get(field),
                expected_path,
                f"evals/promotion.json.evidence.{field}",
            )
        stages = raw.get("stage_manifests")
        if not isinstance(stages, dict) or set(stages) != set(STAGE_PATHS):
            self.fail(
                "evals/promotion.json.evidence.stage_manifests must exactly cover "
                "capture, blind, grading, and oracle"
            )
            return
        for stage, expected_path in STAGE_PATHS.items():
            artifact_ref(
                stages.get(stage),
                expected_path,
                f"evals/promotion.json.evidence.stage_manifests.{stage}",
            )

    def filesystem_runtime_entries(self) -> dict[str, bytes] | None:
        if not self.plugin.is_dir():
            return None
        entries: dict[str, bytes] = {}
        for path in sorted(self.plugin.rglob("*")):
            if not path.is_file():
                continue
            try:
                entries[path.relative_to(self.plugin).as_posix()] = path.read_bytes()
            except OSError as exc:
                self.fail(f"{self.relative(path)}: unable to hash runtime file: {exc}")
                return None
        return entries

    def git_runtime_entries(self, commit: str) -> dict[str, bytes] | None:
        listing = self.git_text(
            "ls-tree", "-r", "--name-only", commit, "--", PLUGIN_RELATIVE_PATH[2:]
        )
        if listing is None:
            return None
        prefix = f"plugins/{PLUGIN_NAME}/"
        entries: dict[str, bytes] = {}
        for repository_path in listing.splitlines():
            if not repository_path.startswith(prefix):
                self.fail(f"Git runtime listing escaped {prefix}: {repository_path}")
                return None
            content = self.git_bytes("show", f"{commit}:{repository_path}")
            if content is None:
                return None
            entries[repository_path.removeprefix(prefix)] = content
        return entries

    def hash_runtime_entries(
        self,
        entries: dict[str, bytes],
        *,
        version_override: str | None = None,
    ) -> str:
        digest = hashlib.sha256()
        for relative_path in sorted(entries):
            content = entries[relative_path]
            if relative_path == ".codex-plugin/plugin.json" and version_override:
                content = self.replace_manifest_version(content, version_override)
            encoded_path = relative_path.encode("utf-8")
            digest.update(len(encoded_path).to_bytes(8, "big"))
            digest.update(encoded_path)
            digest.update(len(content).to_bytes(8, "big"))
            digest.update(content)
        return digest.hexdigest()

    def hash_installed_plugin_entries(self, entries: dict[str, bytes]) -> str:
        """Match Codex's installed payload tree hash used by the frozen protocol."""

        records: list[tuple[str, str, str | None]] = []
        directories: set[str] = set()
        for relative_path, content in entries.items():
            parts = PurePosixPath(relative_path).parts
            for depth in range(1, len(parts)):
                directories.add(PurePosixPath(*parts[:depth]).as_posix())
            records.append(
                (relative_path, "file", hashlib.sha256(content).hexdigest())
            )
        records.extend((relative, "directory", None) for relative in directories)
        digest = hashlib.sha256()
        for relative_path, kind, content_hash in sorted(records):
            if kind == "directory":
                digest.update(f"D\0{relative_path}\0".encode("utf-8"))
            else:
                digest.update(f"F\0{relative_path}\0".encode("utf-8"))
                assert content_hash is not None
                digest.update(bytes.fromhex(content_hash))
        return digest.hexdigest()

    def replace_manifest_version(self, content: bytes, version: str) -> bytes:
        pattern = re.compile(rb'("version"\s*:\s*)"[^"\r\n]*"')
        replacement = json.dumps(version).encode("utf-8")
        normalized, count = pattern.subn(lambda match: match.group(1) + replacement, content)
        if count != 1:
            self.fail("plugin.json must contain exactly one replaceable version field")
            return content
        return normalized

    def git_bytes(self, *arguments: str) -> bytes | None:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), *arguments],
                check=False,
                capture_output=True,
            )
        except OSError as exc:
            self.fail(f"unable to execute Git for promotion validation: {exc}")
            return None
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace").strip()
            self.fail(f"Git promotion check failed: {' '.join(arguments)}: {stderr}")
            return None
        return result.stdout

    def git_text(self, *arguments: str) -> str | None:
        output = self.git_bytes(*arguments)
        return output.decode("utf-8").strip() if output is not None else None

    def git_is_ancestor(self, ancestor: str, descendant: str) -> bool:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), "merge-base", "--is-ancestor", ancestor, descendant],
                check=False,
                capture_output=True,
            )
        except OSError as exc:
            self.fail(f"unable to execute Git for promotion ancestry: {exc}")
            return False
        if result.returncode == 0:
            return True
        if result.returncode == 1:
            return False
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        self.fail(f"Git promotion ancestry check failed: {stderr}")
        return False

    def validate_packaged_runtime(self) -> None:
        if not self.plugin.is_dir():
            self.fail("plugins/aimwright: packaged plugin directory is missing")
            return
        root_entries = {path.name for path in self.plugin.iterdir()}
        unexpected_entries = sorted(root_entries - PACKAGED_ROOT_ENTRIES)
        if unexpected_entries:
            self.fail(
                f"plugins/aimwright: unexpected packaged components {unexpected_entries}"
            )
        actual_files = {
            path.relative_to(self.plugin).as_posix()
            for path in self.plugin.rglob("*")
            if path.is_file()
        }
        missing_files = sorted(EXPECTED_PLUGIN_FILES - actual_files)
        extra_files = sorted(actual_files - EXPECTED_PLUGIN_FILES)
        if missing_files:
            self.fail(f"plugins/aimwright: missing registered runtime files {missing_files}")
        if extra_files:
            self.fail(f"plugins/aimwright: unregistered runtime files {extra_files}")
        for path in self.plugin.rglob("*"):
            if path.is_symlink():
                self.fail(f"{self.relative(path)}: symlinks are forbidden in the plugin")
                continue
            if path.name.lower() in FORBIDDEN_RUNTIME_NAMES:
                self.fail(f"{self.relative(path)}: forbidden runtime component exists")
            if path.is_file() and path.suffix.lower() in SCRIPT_SUFFIXES:
                self.fail(f"{self.relative(path)}: runtime script files are forbidden")

    def validate_repository_hygiene(self) -> None:
        gitignore = self.read_text(self.root / ".gitignore")
        required_ignore = "evals/prompt-author-execution/"
        if gitignore is None or required_ignore not in {
            line.strip() for line in gitignore.splitlines()
        }:
            self.fail(
                ".gitignore must contain the exact canonical prompt-author "
                "evidence path"
            )
        tracked = self.git_text(
            "ls-files", "--", PROMPT_AUTHOR_EVIDENCE_PATH.as_posix()
        )
        if tracked is not None and tracked.strip():
            self.fail(
                "evals/prompt-author-execution must remain local and untracked"
            )
        evidence_root = self.root / PROMPT_AUTHOR_EVIDENCE_PATH
        if evidence_root.exists():
            ledger = evidence_root / prompt_author_contract.LEDGER_NAME
            try:
                prompt_author_contract.verify_execution_ledger(ledger, self.root)
            except (
                prompt_author_contract.PromptAuthorError,
                prompt_seal_contract.PromptSealError,
                OSError,
            ) as exc:
                self.fail(
                    f"evals/prompt-author-execution: invalid canonical evidence: {exc}"
                )
        ignored_parts = {
            ".git",
            ".eval-runs",
            ".venv",
            "__pycache__",
            "prompt-author-execution",
        }
        for path in self.root.rglob("*"):
            if ignored_parts.intersection(path.parts):
                continue
            if path.is_symlink():
                self.fail(f"{self.relative(path)}: repository symlinks are not allowed")
                continue
            if not path.is_file() or path.suffix.lower() not in {
                ".json",
                ".md",
                ".yaml",
                ".yml",
            }:
                continue
            text = self.read_text(path)
            if text is not None and PLACEHOLDER in text:
                self.fail(f"{self.relative(path)}: contains an unresolved placeholder")

    def validate_markdown_links(self, base: Path, source: Path, text: str) -> None:
        for raw_target in MARKDOWN_LINK_RE.findall(text):
            target = raw_target.strip().split("#", 1)[0]
            if not target or "://" in target or target.startswith(("#", "mailto:")):
                continue
            self.validate_confined_path(
                base,
                target,
                f"{self.relative(source)} link `{raw_target}`",
                require_file=True,
            )

    def validate_https_url(self, value: Any, label: str) -> None:
        parsed = urlparse(value) if isinstance(value, str) else None
        if parsed is None or parsed.scheme != "https" or not parsed.netloc:
            self.fail(f"{label} must be an absolute https:// URL")

    def validate_confined_path(
        self,
        base: Path,
        raw_path: Any,
        label: str,
        *,
        require_file: bool = False,
        require_directory: bool = False,
        expected: Path | None = None,
    ) -> None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            self.fail(f"{label} must be a non-empty relative path")
            return
        normalized = PurePosixPath(raw_path.replace("\\", "/"))
        if normalized.is_absolute() or ".." in normalized.parts:
            self.fail(f"{label} must stay inside the repository")
            return
        resolved_base = base.resolve()
        resolved = (base / normalized.as_posix()).resolve()
        if not resolved.is_relative_to(resolved_base):
            self.fail(f"{label} must stay inside the repository")
            return
        if expected is not None and resolved != expected.resolve():
            self.fail(f"{label} resolves to the wrong local component")
        if require_file and not resolved.is_file():
            self.fail(f"{label} points to a missing file")
        if require_directory and not resolved.is_dir():
            self.fail(f"{label} points to a missing directory")

    def normalize_contract_path(self, raw_path: Any) -> str | None:
        if not isinstance(raw_path, str):
            return None
        candidate = PurePosixPath(raw_path.replace("\\", "/"))
        if candidate.is_absolute() or ".." in candidate.parts:
            return None
        normalized = candidate.as_posix().rstrip("/")
        return normalized or None

    def reject_placeholders(self, value: Any, label: str) -> None:
        if isinstance(value, str):
            if PLACEHOLDER in value:
                self.fail(f"{label} contains an unresolved placeholder")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                self.reject_placeholders(item, f"{label}[{index}]")
        elif isinstance(value, dict):
            for key, item in value.items():
                self.reject_placeholders(item, f"{label}.{key}")


def validate_repository(root: Path) -> list[str]:
    """Return every validation error for ``root`` without mutating it."""
    return Validator(root).validate()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate the Aimwright repository")
    parser.add_argument(
        "root",
        nargs="?",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root (defaults to the parent of scripts/)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    errors = validate_repository(args.root)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(
        f"OK: mirrored applicable official structural checks and validated "
        f"{len(EXPECTED_SKILLS)} registered Aimwright skills"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
