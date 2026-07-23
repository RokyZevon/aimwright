#!/usr/bin/env python3
"""Derive and validate the frozen direct-identity policy for blind grading.

The policy is derived from the exact Git blobs used by the two plugin arms.  It
does not attempt to hide behavioral differences between the arms.  Instead, it
enumerates direct skill identities so the blind-bundle builder can remove those
identities without deleting ordinary, score-relevant methodology language.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any, Iterable


SCHEMA_VERSION = 1
ALGORITHM = "payload-derived-direct-skill-identity-v1"
PLACEHOLDER = "<REDACTED_SKILL_NAME>"
ARM_ORDER = ("aimwright", "superpowers")
DEFAULT_SKILL_ROOTS = {
    "aimwright": "plugins/aimwright/skills",
    "superpowers": "skills",
}
DEFAULT_EXPECTED_COUNTS = {"aimwright": 3, "superpowers": 14}

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class IdentityPolicyError(RuntimeError):
    """Raised when a blind-identity policy cannot be trusted."""


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise IdentityPolicyError(message)


def _exact_keys(value: Any, keys: set[str], label: str) -> dict[str, Any]:
    _require(isinstance(value, dict), f"{label} must be an object")
    actual = set(value)
    _require(actual == keys, f"{label} keys differ: expected {sorted(keys)}, got {sorted(actual)}")
    return value


def _run_git(repository: Path, *args: str) -> bytes:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repository), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise IdentityPolicyError(f"cannot execute Git for {repository}: {exc}") from exc
    if completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        raise IdentityPolicyError(
            f"Git command failed ({completed.returncode}) in {repository}: {args!r}"
            + (f"\n{stderr}" if stderr else "")
        )
    return completed.stdout


def _verify_repository_and_commit(repository: Path, commit: str, arm: str) -> Path:
    resolved = repository.resolve()
    _require(resolved.is_dir(), f"{arm} repository is not a directory: {resolved}")
    root = Path(
        _run_git(resolved, "rev-parse", "--show-toplevel")
        .decode("utf-8", errors="strict")
        .strip()
    ).resolve()
    _require(root == resolved, f"{arm} repository must be its Git root")
    _require(COMMIT_RE.fullmatch(commit) is not None, f"{arm} commit must be a full Git SHA")
    selected = (
        _run_git(resolved, "rev-parse", "--verify", f"{commit}^{{commit}}")
        .decode("ascii", errors="strict")
        .strip()
    )
    _require(selected == commit, f"{arm} commit resolved to {selected}, expected {commit}")
    return resolved


def _git_tree(repository: Path, commit: str, skill_root: str) -> dict[str, tuple[str, str, str]]:
    root = PurePosixPath(skill_root)
    _require(
        not root.is_absolute() and ".." not in root.parts and root.as_posix() == skill_root,
        f"skill root is not a canonical repository-relative path: {skill_root!r}",
    )
    raw = _run_git(
        repository,
        "ls-tree",
        "-r",
        "-z",
        "--full-tree",
        commit,
        "--",
        skill_root,
    )
    entries: dict[str, tuple[str, str, str]] = {}
    for row in raw.split(b"\0"):
        if not row:
            continue
        try:
            metadata, path_bytes = row.split(b"\t", 1)
            mode, object_type, object_id = metadata.decode("ascii").split(" ")
            relative = path_bytes.decode("utf-8", errors="strict")
        except (ValueError, UnicodeError) as exc:
            raise IdentityPolicyError("cannot parse skill Git tree") from exc
        _require(relative not in entries, f"duplicate Git tree path {relative!r}")
        _require(
            object_type == "blob" and mode in {"100644", "100755"},
            f"skill tree contains symlink, submodule, or special entry {relative!r} "
            f"({mode} {object_type})",
        )
        _require(
            PurePosixPath(relative).is_relative_to(root),
            f"skill tree entry escapes {skill_root!r}: {relative!r}",
        )
        entries[relative] = (mode, object_type, object_id)
    _require(bool(entries), f"skill root {skill_root!r} is empty at {commit}")
    return entries


def _blob(repository: Path, object_id: str, path: str) -> bytes:
    raw = _run_git(repository, "cat-file", "blob", object_id)
    try:
        raw.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise IdentityPolicyError(f"identity source is not strict UTF-8: {path}") from exc
    _require(not raw.startswith(b"\xef\xbb\xbf"), f"identity source has a UTF-8 BOM: {path}")
    return raw


def _yaml_scalar(raw: str, label: str) -> str:
    value = raw.strip()
    _require(bool(value), f"{label} must not be empty")
    if value.startswith('"'):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise IdentityPolicyError(f"{label} has an invalid quoted scalar") from exc
        _require(isinstance(parsed, str), f"{label} must be a string")
        value = parsed
    elif value.startswith("'"):
        _require(
            len(value) >= 2 and value.endswith("'"),
            f"{label} has an unterminated quoted scalar",
        )
        value = value[1:-1].replace("''", "'")
    _require(
        value == value.strip()
        and "\n" not in value
        and "\r" not in value
        and not any(ord(character) < 0x20 for character in value),
        f"{label} contains unsupported whitespace or control characters",
    )
    return value


def _frontmatter_name(text: str, path: str) -> tuple[str, int]:
    lines = text.splitlines()
    _require(bool(lines) and lines[0] == "---", f"{path} must begin with YAML frontmatter")
    try:
        closing = lines.index("---", 1)
    except ValueError as exc:
        raise IdentityPolicyError(f"{path} has unterminated YAML frontmatter") from exc
    names = [
        _yaml_scalar(match.group(1), f"{path} frontmatter name")
        for line in lines[1:closing]
        if (match := re.fullmatch(r"name\s*:\s*(.*?)\s*", line))
    ]
    _require(len(names) == 1, f"{path} must contain exactly one frontmatter name")
    return names[0], closing


def _first_h1(text: str, after_line: int, path: str) -> str | None:
    for line in text.splitlines()[after_line + 1 :]:
        match = re.fullmatch(r"#\s+(.+?)(?:\s+#+)?\s*", line)
        if match is None:
            continue
        title = unicodedata.normalize("NFKC", match.group(1).strip())
        _require(bool(title), f"{path} contains an empty H1")
        _require(
            "\n" not in title
            and "\r" not in title
            and not any(ord(character) < 0x20 for character in title),
            f"{path} H1 contains control characters",
        )
        return title
    return None


def _display_name(text: str, path: str) -> str:
    values = [
        _yaml_scalar(match.group(1), f"{path} display_name")
        for line in text.splitlines()
        if (match := re.fullmatch(r"\s*display_name\s*:\s*(.*?)\s*", line))
    ]
    _require(len(values) == 1, f"{path} must contain exactly one display_name")
    return unicodedata.normalize("NFKC", values[0])


def _source_file(path: str, raw: bytes) -> dict[str, str]:
    return {"path": path, "sha256": sha256_bytes(raw)}


def _derive_source(
    repository: Path,
    commit: str,
    arm: str,
    skill_root: str,
    expected_count: int,
) -> dict[str, Any]:
    repository = _verify_repository_and_commit(repository, commit, arm)
    entries = _git_tree(repository, commit, skill_root)
    prefix = skill_root + "/"
    skill_directories = {
        relative[len(prefix) :].split("/", 1)[0]
        for relative in entries
        if relative.startswith(prefix)
    }
    _require(
        len(skill_directories) == expected_count,
        f"{arm} must contain exactly {expected_count} skills, found {len(skill_directories)}",
    )
    skills: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for slug in sorted(skill_directories):
        _require(SLUG_RE.fullmatch(slug) is not None, f"{arm} has invalid skill slug {slug!r}")
        skill_path = f"{skill_root}/{slug}/SKILL.md"
        entry = entries.get(skill_path)
        _require(entry is not None, f"{arm} skill {slug!r} has no top-level SKILL.md")
        mode, _, object_id = entry
        _require(mode == "100644", f"{skill_path} must be a non-executable regular file")
        raw_skill = _blob(repository, object_id, skill_path)
        skill_text = raw_skill.decode("utf-8")
        frontmatter_name, closing = _frontmatter_name(skill_text, skill_path)
        _require(
            SLUG_RE.fullmatch(frontmatter_name) is not None,
            f"{skill_path} has invalid frontmatter name {frontmatter_name!r}",
        )
        _require(
            frontmatter_name == slug,
            f"{skill_path} frontmatter name must equal its directory slug",
        )
        _require(frontmatter_name not in seen_names, f"{arm} repeats skill name {frontmatter_name!r}")
        seen_names.add(frontmatter_name)
        h1 = _first_h1(skill_text, closing, skill_path)
        display_path = f"{skill_root}/{slug}/agents/openai.yaml"
        display_name: str | None = None
        source_files = [_source_file(skill_path, raw_skill)]
        display_entry = entries.get(display_path)
        if display_entry is not None:
            display_mode, _, display_object_id = display_entry
            _require(
                display_mode == "100644",
                f"{display_path} must be a non-executable regular file",
            )
            raw_display = _blob(repository, display_object_id, display_path)
            display_name = _display_name(raw_display.decode("utf-8"), display_path)
            source_files.append(_source_file(display_path, raw_display))
        skills.append(
            {
                "slug": slug,
                "frontmatter_name": frontmatter_name,
                "h1": h1,
                "display_name": display_name,
                "source_files": source_files,
            }
        )
    return {
        "commit": commit,
        "skill_root": skill_root,
        "skill_count": len(skills),
        "skills": skills,
    }


def _policy_without_hash(policy: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in policy.items() if key != "policy_sha256"}


def policy_sha256(policy: dict[str, Any]) -> str:
    return sha256_bytes(canonical_json_bytes(_policy_without_hash(policy)))


def derive_policy(
    *,
    aimwright_repo: Path,
    aimwright_commit: str,
    superpowers_repo: Path,
    superpowers_commit: str,
    skill_roots: dict[str, str] | None = None,
    expected_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    roots = dict(DEFAULT_SKILL_ROOTS if skill_roots is None else skill_roots)
    counts = dict(DEFAULT_EXPECTED_COUNTS if expected_counts is None else expected_counts)
    _require(set(roots) == set(ARM_ORDER), "skill_roots must name exactly both plugin arms")
    _require(set(counts) == set(ARM_ORDER), "expected_counts must name exactly both plugin arms")
    _require(
        all(isinstance(value, int) and not isinstance(value, bool) and value > 0 for value in counts.values()),
        "expected skill counts must be positive integers",
    )
    policy: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "algorithm": ALGORITHM,
        "placeholder": PLACEHOLDER,
        "expected_skill_counts": {arm: counts[arm] for arm in ARM_ORDER},
        "sources": {
            "aimwright": _derive_source(
                aimwright_repo,
                aimwright_commit,
                "aimwright",
                roots["aimwright"],
                counts["aimwright"],
            ),
            "superpowers": _derive_source(
                superpowers_repo,
                superpowers_commit,
                "superpowers",
                roots["superpowers"],
                counts["superpowers"],
            ),
        },
    }
    policy["policy_sha256"] = policy_sha256(policy)
    validate_policy(policy)
    return policy


def _normalized_term(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    return re.sub(r"\s+", " ", normalized).strip().casefold()


def _skill_terms(skill: dict[str, Any]) -> tuple[set[str], set[str]]:
    slug = skill["slug"]
    always = {"$" + slug}
    if any(separator in slug for separator in "-_."):
        always.add(slug)
    humanized = re.sub(r"[-_.]+", " ", slug)
    contextual = {
        value
        for value in (
            humanized,
            skill.get("h1"),
            skill.get("display_name"),
        )
        if isinstance(value, str) and value.strip()
    }
    return always, contextual


def validate_policy(value: Any) -> dict[str, Any]:
    policy = _exact_keys(
        value,
        {
            "schema_version",
            "algorithm",
            "placeholder",
            "expected_skill_counts",
            "sources",
            "policy_sha256",
        },
        "blind identity policy",
    )
    _require(policy["schema_version"] == SCHEMA_VERSION, "unsupported identity policy schema")
    _require(policy["algorithm"] == ALGORITHM, "unsupported identity policy algorithm")
    _require(policy["placeholder"] == PLACEHOLDER, "identity policy placeholder drifted")
    counts = _exact_keys(
        policy["expected_skill_counts"], set(ARM_ORDER), "identity expected_skill_counts"
    )
    _require(
        all(isinstance(counts[arm], int) and not isinstance(counts[arm], bool) and counts[arm] > 0
            for arm in ARM_ORDER),
        "identity expected counts must be positive integers",
    )
    sources = _exact_keys(policy["sources"], set(ARM_ORDER), "identity sources")
    for arm in ARM_ORDER:
        source = _exact_keys(
            sources[arm],
            {"commit", "skill_root", "skill_count", "skills"},
            f"identity source {arm}",
        )
        _require(COMMIT_RE.fullmatch(source["commit"]) is not None, f"{arm} source commit is invalid")
        _require(
            isinstance(source["skill_root"], str)
            and bool(source["skill_root"])
            and not PurePosixPath(source["skill_root"]).is_absolute()
            and ".." not in PurePosixPath(source["skill_root"]).parts,
            f"{arm} skill_root is invalid",
        )
        skills = source["skills"]
        _require(isinstance(skills, list), f"{arm} skills must be an array")
        _require(
            source["skill_count"] == counts[arm] == len(skills),
            f"{arm} identity skill count is inconsistent",
        )
        slugs: list[str] = []
        source_paths: set[str] = set()
        for index, raw_skill in enumerate(skills):
            skill = _exact_keys(
                raw_skill,
                {"slug", "frontmatter_name", "h1", "display_name", "source_files"},
                f"{arm} skill[{index}]",
            )
            slug = skill["slug"]
            _require(
                isinstance(slug, str) and SLUG_RE.fullmatch(slug) is not None,
                f"{arm} skill[{index}] slug is invalid",
            )
            _require(skill["frontmatter_name"] == slug, f"{arm} skill name differs from slug")
            for key in ("h1", "display_name"):
                _require(
                    skill[key] is None
                    or (
                        isinstance(skill[key], str)
                        and bool(skill[key].strip())
                        and "\n" not in skill[key]
                        and "\r" not in skill[key]
                    ),
                    f"{arm} skill {slug!r} {key} is invalid",
                )
            files = skill["source_files"]
            _require(isinstance(files, list) and bool(files), f"{arm} skill {slug!r} has no sources")
            expected_skill_path = f"{source['skill_root']}/{slug}/SKILL.md"
            paths: list[str] = []
            for file_index, raw_file in enumerate(files):
                source_file = _exact_keys(
                    raw_file,
                    {"path", "sha256"},
                    f"{arm} skill {slug!r} source[{file_index}]",
                )
                path = source_file["path"]
                _require(
                    isinstance(path, str)
                    and path.startswith(f"{source['skill_root']}/{slug}/")
                    and not PurePosixPath(path).is_absolute()
                    and ".." not in PurePosixPath(path).parts,
                    f"{arm} skill {slug!r} source path is invalid",
                )
                _require(
                    isinstance(source_file["sha256"], str)
                    and SHA256_RE.fullmatch(source_file["sha256"]) is not None,
                    f"{arm} skill {slug!r} source hash is invalid",
                )
                _require(path not in source_paths, f"{arm} repeats identity source {path!r}")
                source_paths.add(path)
                paths.append(path)
            _require(paths[0] == expected_skill_path, f"{arm} skill {slug!r} does not bind SKILL.md first")
            _require(
                len(paths) <= 2
                and (
                    len(paths) == 1
                    or paths[1] == f"{source['skill_root']}/{slug}/agents/openai.yaml"
                ),
                f"{arm} skill {slug!r} has an unexpected identity source",
            )
            _require(
                (skill["display_name"] is None) == (len(paths) == 1),
                f"{arm} skill {slug!r} display source is inconsistent",
            )
            slugs.append(slug)
        _require(slugs == sorted(set(slugs)), f"{arm} skills are duplicated or unsorted")
    expected_hash = policy_sha256(policy)
    _require(
        policy["policy_sha256"] == expected_hash
        and isinstance(policy["policy_sha256"], str)
        and SHA256_RE.fullmatch(policy["policy_sha256"]) is not None,
        "identity policy_sha256 is inconsistent",
    )
    return policy


def always_terms(policy: dict[str, Any]) -> list[str]:
    validated = validate_policy(policy)
    terms: set[str] = set()
    for source in validated["sources"].values():
        for skill in source["skills"]:
            direct, _ = _skill_terms(skill)
            terms.update(direct)
    return sorted(terms, key=lambda item: (-len(item), _normalized_term(item)))


def contextual_terms(policy: dict[str, Any]) -> list[str]:
    validated = validate_policy(policy)
    terms: dict[str, str] = {}
    for source in validated["sources"].values():
        for skill in source["skills"]:
            _, contextual = _skill_terms(skill)
            for term in contextual:
                normalized = _normalized_term(term)
                terms.setdefault(normalized, unicodedata.normalize("NFKC", term).strip())
    return sorted(terms.values(), key=lambda item: (-len(item), _normalized_term(item)))


def source_file_bindings(policy: dict[str, Any]) -> list[dict[str, str]]:
    validated = validate_policy(policy)
    bindings: list[dict[str, str]] = []
    for arm in ARM_ORDER:
        for skill in validated["sources"][arm]["skills"]:
            bindings.extend(dict(item) for item in skill["source_files"])
    return sorted(bindings, key=lambda item: item["path"])


def source_commits(policy: dict[str, Any]) -> dict[str, str]:
    validated = validate_policy(policy)
    return {
        arm: validated["sources"][arm]["commit"]
        for arm in ARM_ORDER
    }
