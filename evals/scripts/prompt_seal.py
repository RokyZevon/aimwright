#!/usr/bin/env python3
"""Apply and verify the post-runtime-lock scored-prompt seal.

The evaluated candidate is a direct, single-parent child of an explicit runtime
lock.  That child must modify exactly the two prompt registries, and the only
changed bytes in those files must be JSON string tokens at preregistered
user-facing prompt pointers.

``apply`` mechanically splices an isolated prompt author's strings into the
runtime-lock registries without exposing any non-prompt byte to accidental
rewrites.  ``verify`` recomputes the complete Git/JSON/byte proof and emits the
record that ``freeze_evaluation.py`` embeds in ``freeze.json``.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

sys.dont_write_bytecode = True


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
CORE_PATH = "evals/core-cases.json"
TRIGGER_PATH = "evals/trigger-cases.json"
SCENARIO_PATH = "evals/scenarios.md"
AUTHOR_CONTRACT_PATH = "evals/prompt-author-contract.md"
CORE_SCHEMA_PATH = "evals/schemas/core-case.schema.json"
TRIGGER_SCHEMA_PATH = "evals/schemas/trigger-cases.schema.json"
AUTHORING_SCHEMA_PATH = "evals/schemas/prompt-authoring-output.schema.json"
AUTHOR_BRIEF_SCHEMA_PATH = "evals/schemas/prompt-author-brief.schema.json"
AUTHOR_EXECUTION_SCHEMA_PATH = "evals/schemas/prompt-author-execution.schema.json"
SEAL_SCHEMA_PATH = "evals/schemas/prompt-seal.schema.json"
PROMPT_PATHS = (CORE_PATH, TRIGGER_PATH)
SOURCE_PATHS = (
    SCENARIO_PATH,
    AUTHOR_CONTRACT_PATH,
    CORE_SCHEMA_PATH,
    TRIGGER_SCHEMA_PATH,
    AUTHOR_BRIEF_SCHEMA_PATH,
    AUTHORING_SCHEMA_PATH,
    AUTHOR_EXECUTION_SCHEMA_PATH,
)
RUNTIME_PATHS = (".agents/plugins/marketplace.json", "plugins/aimwright")
AUTHOR_EXECUTION_EVIDENCE_PATH = "evals/prompt-author-execution"
POLICY = "runtime-lock-direct-child-prompt-token-bytes-v1"
DESCRIPTION_NGRAM_WORDS = 8

COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
NUMBER_RE = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")
WORD_RE = re.compile(r"[a-z0-9]+")
CORE_PROMPT_POINTER_RE = re.compile(
    r"^/cases/[0-9]+/prompt/(?:initial|followups/[0-9]+/text)$"
)
TRIGGER_PROMPT_POINTER_RE = re.compile(
    r"^/cases/[0-9]+/(?:prompt|prompt_template)$"
)
FORBIDDEN_LABEL_RE = re.compile(
    r"(?i)(?:"
    r"\baimwright\b|"
    r"\bsuperpowers\b|"
    r"\bshape-goal\b|"
    r"\btrace-failure\b|"
    r"\bprove-outcome\b|"
    r"\bbrainstorming\b|"
    r"\bsystematic-debugging\b|"
    r"\bverification-before-completion\b"
    r")"
)
AUTHOR_VISIBLE_FOCUS = {
    "goal_shaping": "design_ambiguity",
    "failure_tracing": "observed_malfunction",
    "outcome_proof": "acceptance_readiness",
    "translation": "translation",
    "explanation": "explanation",
    "trivial_edit": "trivial_edit",
    "one_line_config": "one_line_config",
    "fact_retrieval": "fact_retrieval",
    "status_reporting": "status_reporting",
    "complex_but_clear": "complex_but_clear",
    "review_without_acceptance": "review_without_acceptance",
    "simple_diagnosis_only": "simple_diagnosis_only",
}
IDENTITY_NEUTRALITY_POLICY = "normalized-arm-skill-identity-scan-v1"
FORBIDDEN_IDENTITY_TOKENS = frozenset(
    {
        "aimwright",
        "superpowers",
        "rokyzevon",
        "brainstorm",
        "brainstorming",
        "brainstormed",
    }
)
FORBIDDEN_COMPACT_TOKENS = {
    "aimwright": "aimwright",
    "superpowers": "superpowers",
    "rokyzevon": "rokyzevon",
    "shapegoal": "shape-goal",
    "goalshape": "shape-goal",
    "goalshaping": "shape-goal",
    "shapinggoal": "shape-goal",
    "tracefailure": "trace-failure",
    "failuretrace": "trace-failure",
    "failuretracing": "trace-failure",
    "tracingfailure": "trace-failure",
    "proveoutcome": "prove-outcome",
    "outcomeprove": "prove-outcome",
    "outcomeproof": "prove-outcome",
    "proofoutcome": "prove-outcome",
    "systematicdebugging": "systematic-debugging",
    "debuggingsystematic": "systematic-debugging",
    "verificationbeforecompletion": "verification-before-completion",
    "completionverification": "verification-before-completion",
}
FORBIDDEN_IDENTITY_PAIRS = (
    (
        frozenset({"shape", "shapes", "shaped", "shaping"}),
        frozenset({"goal", "goals"}),
        "shape-goal",
    ),
    (
        frozenset({"trace", "traces", "traced", "tracing"}),
        frozenset({"failure", "failures", "failed", "failing"}),
        "trace-failure",
    ),
    (
        frozenset(
            {"prove", "proves", "proved", "proven", "proving", "proof", "proofs"}
        ),
        frozenset({"outcome", "outcomes"}),
        "prove-outcome",
    ),
    (
        frozenset({"systematic", "systematically"}),
        frozenset({"debug", "debugs", "debugged", "debugging"}),
        "systematic-debugging",
    ),
    (
        frozenset(
            {"verification", "verify", "verifies", "verified", "verifying"}
        ),
        frozenset(
            {"completion", "complete", "completes", "completed", "completing"}
        ),
        "verification-before-completion",
    ),
)


class PromptSealError(RuntimeError):
    """Raised when the prompt-authoring or seal lifecycle is not mechanical."""


def _identity_tokens(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[a-z0-9]+", normalized)


def identity_neutrality_violations(
    text: str, *, extra_labels: Iterable[str] = ()
) -> list[str]:
    """Find normalized arm, skill, user, or repository identities in text."""

    tokens = _identity_tokens(text)
    compact = "".join(tokens)
    violations: set[str] = {
        token for token in tokens if token in FORBIDDEN_IDENTITY_TOKENS
    }
    violations.update(
        label
        for token in tokens
        if (label := FORBIDDEN_COMPACT_TOKENS.get(token)) is not None
    )
    violations.update(
        label
        for compact_token, label in FORBIDDEN_COMPACT_TOKENS.items()
        if compact_token in compact
    )
    for parts, label in (
        (("aim", "wright"), "aimwright"),
        (("super", "powers"), "superpowers"),
        (("roky", "zevon"), "rokyzevon"),
    ):
        if any(
            tokens[index : index + len(parts)] == list(parts)
            for index in range(len(tokens) - len(parts) + 1)
        ):
            violations.add(label)
    for label in extra_labels:
        label_tokens = _identity_tokens(label)
        if not label_tokens:
            continue
        joined = "".join(label_tokens)
        if (
            joined in compact
            or any(
                tokens[index : index + len(label_tokens)] == label_tokens
                for index in range(len(tokens) - len(label_tokens) + 1)
            )
        ):
            violations.add(f"dynamic:{joined}")
    for left, right, label in FORBIDDEN_IDENTITY_PAIRS:
        left_positions = [index for index, token in enumerate(tokens) if token in left]
        right_positions = [
            index for index, token in enumerate(tokens) if token in right
        ]
        if any(
            0 < abs(left_index - right_index) <= 3
            for left_index in left_positions
            for right_index in right_positions
        ):
            violations.add(label)
    return sorted(violations)


def assert_identity_neutral_text(
    text: str, label: str, *, extra_labels: Iterable[str] = ()
) -> None:
    violations = identity_neutrality_violations(text, extra_labels=extra_labels)
    if violations:
        raise PromptSealError(
            f"{label} exposes forbidden arm/skill/user/repository identity: "
            + ", ".join(violations)
        )


def assert_identity_neutral_payload(
    raw: bytes, label: str, *, extra_labels: Iterable[str] = ()
) -> None:
    """Scan both raw UTF-8 and decoded JSON so escapes cannot hide identity."""

    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise PromptSealError(f"{label} is not UTF-8: {exc}") from exc
    assert_identity_neutral_text(text, label, extra_labels=extra_labels)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return
    assert_identity_neutral_text(
        canonical_json(value).decode("utf-8"),
        f"{label} decoded JSON",
        extra_labels=extra_labels,
    )


@dataclass(frozen=True)
class JsonDocument:
    value: Any
    text: str
    string_tokens: dict[str, tuple[int, int]]


def canonical_json(value: Any) -> bytes:
    try:
        rendered = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise PromptSealError(f"value is not canonical JSON: {exc}") from exc
    return rendered.encode("utf-8")


def rendered_json(value: Any) -> bytes:
    try:
        rendered = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise PromptSealError(f"value is not renderable JSON: {exc}") from exc
    return (rendered + "\n").encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _reject_constant(value: str) -> Any:
    raise PromptSealError(f"non-finite JSON number is forbidden: {value}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PromptSealError(f"duplicate JSON object key is forbidden: {key!r}")
        result[key] = value
    return result


def strict_json_bytes(raw: bytes, label: str) -> JsonDocument:
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise PromptSealError(f"{label} is not strict UTF-8: {exc}") from exc
    try:
        value = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except PromptSealError:
        raise
    except json.JSONDecodeError as exc:
        raise PromptSealError(f"{label} is invalid JSON: {exc}") from exc
    scanner = _JsonSpanScanner(text, label)
    scanned = scanner.parse()
    if not _typed_equal(value, scanned):
        raise PromptSealError(f"{label} JSON parser disagreement")
    return JsonDocument(value=value, text=text, string_tokens=scanner.string_tokens)


class _JsonSpanScanner:
    """Small strict JSON grammar that records source spans for string values."""

    def __init__(self, text: str, label: str) -> None:
        self.text = text
        self.label = label
        self.position = 0
        self.decoder = json.JSONDecoder()
        self.string_tokens: dict[str, tuple[int, int]] = {}

    def parse(self) -> Any:
        self._space()
        value = self._value("")
        self._space()
        if self.position != len(self.text):
            self._error("trailing content")
        return value

    def _space(self) -> None:
        while self.position < len(self.text) and self.text[self.position] in " \t\r\n":
            self.position += 1

    def _error(self, message: str) -> None:
        raise PromptSealError(
            f"{self.label} has invalid JSON near character {self.position}: {message}"
        )

    def _string(self) -> tuple[str, int, int]:
        start = self.position
        try:
            value, end = self.decoder.raw_decode(self.text, start)
        except json.JSONDecodeError as exc:
            self._error(str(exc))
        if not isinstance(value, str):
            self._error("expected a JSON string")
        self.position = end
        return value, start, end

    def _value(self, pointer: str) -> Any:
        self._space()
        if self.position >= len(self.text):
            self._error("unexpected end of input")
        current = self.text[self.position]
        if current == "{":
            return self._object(pointer)
        if current == "[":
            return self._array(pointer)
        if current == '"':
            value, start, end = self._string()
            self.string_tokens[pointer] = (start, end)
            return value
        try:
            value, end = self.decoder.raw_decode(self.text, self.position)
        except json.JSONDecodeError as exc:
            self._error(str(exc))
        if isinstance(value, (dict, list, str)):
            self._error("unexpected structured value")
        self.position = end
        return value

    def _object(self, pointer: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        self.position += 1
        self._space()
        if self.position < len(self.text) and self.text[self.position] == "}":
            self.position += 1
            return result
        while True:
            self._space()
            if self.position >= len(self.text) or self.text[self.position] != '"':
                self._error("object key must be a string")
            key, _, _ = self._string()
            if key in result:
                self._error(f"duplicate object key {key!r}")
            self._space()
            if self.position >= len(self.text) or self.text[self.position] != ":":
                self._error("missing colon after object key")
            self.position += 1
            child = f"{pointer}/{_escape_pointer(key)}"
            result[key] = self._value(child)
            self._space()
            if self.position >= len(self.text):
                self._error("unterminated object")
            if self.text[self.position] == "}":
                self.position += 1
                return result
            if self.text[self.position] != ",":
                self._error("expected comma between object members")
            self.position += 1

    def _array(self, pointer: str) -> list[Any]:
        result: list[Any] = []
        self.position += 1
        self._space()
        if self.position < len(self.text) and self.text[self.position] == "]":
            self.position += 1
            return result
        while True:
            child = f"{pointer}/{len(result)}"
            result.append(self._value(child))
            self._space()
            if self.position >= len(self.text):
                self._error("unterminated array")
            if self.text[self.position] == "]":
                self.position += 1
                return result
            if self.text[self.position] != ",":
                self._error("expected comma between array items")
            self.position += 1


def _escape_pointer(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _typed_equal(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return list(left) == list(right) and all(
            _typed_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _typed_equal(first, second) for first, second in zip(left, right)
        )
    return bool(left == right)


def _typed_differences(left: Any, right: Any, pointer: str = "") -> set[str]:
    if type(left) is not type(right):
        return {pointer}
    if isinstance(left, dict):
        differences: set[str] = (
            {f"{pointer}/@member-order"} if list(left) != list(right) else set()
        )
        for key in left.keys() & right.keys():
            differences.update(
                _typed_differences(
                    left[key], right[key], f"{pointer}/{_escape_pointer(key)}"
                )
            )
        return differences
    if isinstance(left, list):
        differences: set[str] = (
            {f"{pointer}/@length"} if len(left) != len(right) else set()
        )
        for index, (first, second) in enumerate(zip(left, right)):
            differences.update(
                _typed_differences(first, second, f"{pointer}/{index}")
            )
        return differences
    return set() if left == right else {pointer}


def _run(
    argv: list[str],
    *,
    cwd: Path | None = None,
    accepted: Iterable[int] = (0,),
) -> subprocess.CompletedProcess[bytes]:
    try:
        completed = subprocess.run(
            argv,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise PromptSealError(f"cannot execute {argv!r}: {exc}") from exc
    if completed.returncode not in set(accepted):
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        raise PromptSealError(
            f"command failed ({completed.returncode}): {argv!r}"
            + (f"\n{stderr}" if stderr else "")
        )
    return completed


def repository_root(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_dir():
        raise PromptSealError(f"repository is not a directory: {resolved}")
    discovered = Path(
        _run(["git", "-C", str(resolved), "rev-parse", "--show-toplevel"])
        .stdout.decode("utf-8", errors="strict")
        .strip()
    ).resolve()
    if discovered != resolved:
        raise PromptSealError(f"repository must be its Git root: {resolved}")
    return resolved


def resolve_commit(repository: Path, commit: str, label: str) -> str:
    if not COMMIT_RE.fullmatch(commit):
        raise PromptSealError(
            f"{label} must be a full lowercase 40-character commit SHA"
        )
    resolved = (
        _run(
            [
                "git",
                "-C",
                str(repository),
                "rev-parse",
                "--verify",
                f"{commit}^{{commit}}",
            ]
        )
        .stdout.decode("ascii", errors="strict")
        .strip()
    )
    if resolved != commit:
        raise PromptSealError(f"{label} resolved to {resolved}, expected {commit}")
    return resolved


def committed_bytes(repository: Path, commit: str, path: str) -> bytes:
    return _run(
        ["git", "-C", str(repository), "show", f"{commit}:{path}"]
    ).stdout


def _commit_parent(repository: Path, prompt_seal_commit: str) -> str:
    raw = (
        _run(
            [
                "git",
                "-C",
                str(repository),
                "rev-list",
                "--parents",
                "-n",
                "1",
                prompt_seal_commit,
            ]
        )
        .stdout.decode("ascii", errors="strict")
        .strip()
        .split()
    )
    if len(raw) != 2 or raw[0] != prompt_seal_commit:
        raise PromptSealError(
            "prompt-seal commit must have exactly one parent (merge and root commits "
            "are forbidden)"
        )
    return raw[1]


def _changed_paths(
    repository: Path, runtime_lock_commit: str, prompt_seal_commit: str
) -> list[str]:
    raw = _run(
        [
            "git",
            "-C",
            str(repository),
            "diff",
            "--name-status",
            "-z",
            "--no-renames",
            runtime_lock_commit,
            prompt_seal_commit,
        ]
    ).stdout
    tokens = raw.split(b"\0")
    if tokens and tokens[-1] == b"":
        tokens.pop()
    if len(tokens) % 2:
        raise PromptSealError("cannot parse prompt-seal changed paths")
    changes: list[tuple[str, str]] = []
    for index in range(0, len(tokens), 2):
        status = tokens[index].decode("ascii", errors="strict")
        path = tokens[index + 1].decode("utf-8", errors="strict")
        changes.append((status, path))
    expected = [(status, path) for status, path in changes if path in PROMPT_PATHS]
    if changes != expected or sorted(path for _, path in changes) != sorted(PROMPT_PATHS):
        raise PromptSealError(
            "prompt-seal commit must change exactly evals/core-cases.json and "
            "evals/trigger-cases.json"
        )
    for status, path in changes:
        if status != "M":
            raise PromptSealError(
                f"prompt-seal registry must be an in-place modification, got {status} {path}"
            )
    return sorted(path for _, path in changes)


def _tree_entry(repository: Path, commit: str, path: str) -> tuple[str, str, str]:
    raw = (
        _run(["git", "-C", str(repository), "ls-tree", commit, "--", path])
        .stdout.decode("utf-8", errors="strict")
        .strip()
    )
    try:
        metadata, observed_path = raw.split("\t", 1)
        mode, object_type, object_id = metadata.split(" ")
    except ValueError as exc:
        raise PromptSealError(f"cannot parse Git tree entry for {commit}:{path}") from exc
    if observed_path != path:
        raise PromptSealError(f"Git tree entry path mismatch for {commit}:{path}")
    return mode, object_type, object_id


def _assert_regular_registry_modes(
    repository: Path, runtime_lock_commit: str, prompt_seal_commit: str
) -> None:
    for path in PROMPT_PATHS:
        before = _tree_entry(repository, runtime_lock_commit, path)
        after = _tree_entry(repository, prompt_seal_commit, path)
        if before[0] != "100644" or after[0] != "100644":
            raise PromptSealError(
                f"{path} must remain a non-executable regular Git blob"
            )
        if before[1] != "blob" or after[1] != "blob" or before[0] != after[0]:
            raise PromptSealError(f"{path} type or mode changed in the prompt seal")


def _assert_author_execution_evidence_untracked(
    repository: Path, *commits: str
) -> None:
    for commit in commits:
        tracked = _run(
            [
                "git",
                "-C",
                str(repository),
                "ls-tree",
                "-r",
                "--name-only",
                commit,
                "--",
                AUTHOR_EXECUTION_EVIDENCE_PATH,
            ]
        ).stdout
        if tracked:
            raise PromptSealError(
                "prompt-author execution evidence must remain local and untracked "
                f"at {commit}"
            )


def _runtime_snapshot(repository: Path, commit: str) -> dict[str, Any]:
    raw = _run(
        [
            "git",
            "-C",
            str(repository),
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            commit,
            "--",
            *RUNTIME_PATHS,
        ]
    ).stdout
    entries: list[dict[str, Any]] = []
    for item in raw.split(b"\0"):
        if not item:
            continue
        try:
            metadata, encoded_path = item.split(b"\t", 1)
            mode, object_type, object_id = metadata.decode("ascii").split(" ")
            path = encoded_path.decode("utf-8")
        except (ValueError, UnicodeError) as exc:
            raise PromptSealError("cannot parse runtime Git tree") from exc
        if object_type != "blob" or mode not in {"100644", "100755"}:
            raise PromptSealError(
                f"runtime path has unsupported Git entry: {mode} {object_type} {path}"
            )
        content = _run(
            ["git", "-C", str(repository), "cat-file", "blob", object_id]
        ).stdout
        entries.append(
            {
                "path": path,
                "sha256": sha256_bytes(content),
                "executable": mode == "100755",
            }
        )
    entries.sort(key=lambda item: item["path"])
    required = {
        ".agents/plugins/marketplace.json",
        "plugins/aimwright/.codex-plugin/plugin.json",
    }
    if not required.issubset({entry["path"] for entry in entries}):
        raise PromptSealError("runtime lock is missing required Aimwright payload files")
    return {
        "paths": list(RUNTIME_PATHS),
        "file_count": len(entries),
        "tree_sha256": sha256_bytes(canonical_json(entries)),
    }


def _source_bindings(repository: Path, commit: str) -> dict[str, dict[str, str]]:
    return {
        Path(path).stem.replace(".", "_"): {
            "path": path,
            "sha256": sha256_bytes(committed_bytes(repository, commit, path)),
        }
        for path in SOURCE_PATHS
    }


def _opaque_alias(prefix: str, index: int, count: int) -> str:
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count:
        raise PromptSealError(f"{prefix} alias index is outside the registry")
    return f"{prefix}-{index + 1:02d}"


def core_case_alias(index: int) -> str:
    return _opaque_alias("item-a", index, 12)


def trigger_case_alias(index: int) -> str:
    return _opaque_alias("item-b", index, 18)


def followup_alias(index: int) -> str:
    return _opaque_alias("followup", index, 99)


def event_alias(index: int) -> str:
    return _opaque_alias("event", index, 99)


def registered_author_hidden_identifiers(
    repository: Path, runtime_lock_commit: str
) -> tuple[str, ...]:
    """Return registry identifiers that must never cross the author boundary."""

    repository = repository_root(repository)
    commit = resolve_commit(repository, runtime_lock_commit, "runtime-lock commit")
    identifiers: set[str] = set()
    for registry, path in (("core", CORE_PATH), ("trigger", TRIGGER_PATH)):
        value = strict_json_bytes(
            committed_bytes(repository, commit, path), f"runtime-lock {path}"
        ).value
        _expected_prompt_pointers(value, registry=registry)
        for case in value["cases"]:
            identifiers.add(case["id"])
            if registry != "core":
                continue
            for followup in case["prompt"]["followups"]:
                identifiers.add(followup["id"])
                identifiers.add(followup["after_event"])
            for phase in case["setup"]["phase_changes"]:
                identifiers.add(phase["event_id"])
                identifiers.add(phase["after_followup_id"])
    return tuple(sorted(identifier for identifier in identifiers if identifier))


def assert_no_author_hidden_identifiers(
    payload: bytes, identifiers: Iterable[str], label: str
) -> None:
    text = payload.decode("utf-8", errors="strict")
    compact = "".join(_identity_tokens(text))
    for identifier in identifiers:
        identifier_compact = "".join(_identity_tokens(identifier))
        if identifier in text or (
            identifier_compact and identifier_compact in compact
        ):
            raise PromptSealError(
                f"{label} exposes registered identifier {identifier!r}"
            )


def registered_provisional_prompt_ngrams(
    repository: Path, runtime_lock_commit: str
) -> dict[tuple[str, ...], str]:
    """Return every preregistered eight-word prompt phrase kept from the author."""

    repository = repository_root(repository)
    commit = resolve_commit(repository, runtime_lock_commit, "runtime-lock commit")
    ngrams: dict[tuple[str, ...], str] = {}
    for registry, path in (("core", CORE_PATH), ("trigger", TRIGGER_PATH)):
        value = strict_json_bytes(
            committed_bytes(repository, commit, path), f"runtime-lock {path}"
        ).value
        for pointer, case_id, kind in _expected_prompt_pointers(
            value, registry=registry
        ):
            words = _normalized_words(_pointer_value(value, pointer))
            for index in range(len(words) - DESCRIPTION_NGRAM_WORDS + 1):
                ngrams[tuple(words[index : index + DESCRIPTION_NGRAM_WORDS])] = (
                    f"{case_id}/{kind}"
                )
    return ngrams


def assert_no_registered_prompt_phrases(
    payload: bytes,
    prompt_ngrams: dict[tuple[str, ...], str],
    label: str,
) -> None:
    words = _normalized_words(payload.decode("utf-8", errors="strict"))
    for index in range(len(words) - DESCRIPTION_NGRAM_WORDS + 1):
        ngram = tuple(words[index : index + DESCRIPTION_NGRAM_WORDS])
        source = prompt_ngrams.get(ngram)
        if source is not None:
            raise PromptSealError(
                f"{label} copies a preregistered {DESCRIPTION_NGRAM_WORDS}-word "
                f"prompt phrase from {source}: {' '.join(ngram)!r}"
            )


def build_author_brief(repository: Path, runtime_lock_commit: str) -> dict[str, Any]:
    """Export semantic case facts under opaque identities, without prompt text."""

    repository = repository_root(repository)
    runtime_lock_commit = resolve_commit(
        repository, runtime_lock_commit, "runtime-lock commit"
    )
    core = strict_json_bytes(
        committed_bytes(repository, runtime_lock_commit, CORE_PATH),
        f"runtime-lock {CORE_PATH}",
    ).value
    trigger = strict_json_bytes(
        committed_bytes(repository, runtime_lock_commit, TRIGGER_PATH),
        f"runtime-lock {TRIGGER_PATH}",
    ).value
    _expected_prompt_pointers(core, registry="core")
    _expected_prompt_pointers(trigger, registry="trigger")
    core_brief: list[dict[str, Any]] = []
    for case_index, case in enumerate(core["cases"]):
        setup = case.get("setup")
        mode = case.get("mode_requirement")
        prompt = case.get("prompt")
        authority = case.get("authority")
        contract = case.get("authoring_contract")
        if not all(
            isinstance(value, dict)
            for value in (setup, mode, prompt, authority, contract)
        ):
            raise PromptSealError(
                f"core case {case.get('id')!r} lacks semantic authoring facts"
            )
        summary = setup.get("summary")
        collaboration_mode = mode.get("initial_collaboration_mode")
        phase_changes = setup.get("phase_changes")
        runtime_followups = prompt.get("followups")
        contract_followups = contract.get("followups")
        boundaries = contract.get("boundaries")
        if (
            not isinstance(summary, str)
            or not summary.strip()
            or not isinstance(contract.get("initial_intent"), str)
            or not contract["initial_intent"].strip()
            or collaboration_mode not in {"plan", "default"}
            or not isinstance(phase_changes, list)
            or not isinstance(runtime_followups, list)
            or not isinstance(contract_followups, list)
            or len(runtime_followups) != len(contract_followups)
            or not isinstance(boundaries, list)
            or not boundaries
            or not all(isinstance(item, str) and item.strip() for item in boundaries)
        ):
            raise PromptSealError(
                f"core case {case.get('id')!r} has invalid semantic authoring facts"
            )
        sanitized_followups: list[dict[str, str]] = []
        followup_aliases: dict[str, str] = {}
        for followup_index, (runtime_followup, authored_followup) in enumerate(
            zip(runtime_followups, contract_followups)
        ):
            if (
                not isinstance(runtime_followup, dict)
                or not isinstance(authored_followup, dict)
                or set(authored_followup)
                != {"followup_id", "delivery_condition", "intent"}
                or authored_followup.get("followup_id") != runtime_followup.get("id")
                or runtime_followup.get("collaboration_mode")
                not in {"plan", "default"}
                or not isinstance(authored_followup.get("delivery_condition"), str)
                or not authored_followup["delivery_condition"].strip()
                or not isinstance(authored_followup.get("intent"), str)
                or not authored_followup["intent"].strip()
            ):
                raise PromptSealError(
                    f"core case {case.get('id')!r} follow-up facts do not "
                    "exactly cover registry order"
                )
            raw_id = runtime_followup["id"]
            alias = followup_alias(followup_index)
            if raw_id in followup_aliases:
                raise PromptSealError("core follow-up identifiers must be unique")
            followup_aliases[raw_id] = alias
            sanitized_followups.append(
                {
                    "id": alias,
                    "delivery_condition": authored_followup["delivery_condition"],
                    "collaboration_mode": runtime_followup["collaboration_mode"],
                    "intent": authored_followup["intent"],
                }
            )
        sanitized_phases: list[dict[str, str]] = []
        for phase_index, phase in enumerate(phase_changes):
            if (
                not isinstance(phase, dict)
                or set(phase) != {"event_id", "after_followup_id", "effect"}
                or phase.get("after_followup_id") not in followup_aliases
                or not isinstance(phase.get("effect"), str)
                or not phase["effect"].strip()
            ):
                raise PromptSealError(
                    f"core case {case.get('id')!r} phase-change facts are malformed"
                )
            sanitized_phases.append(
                {
                    "event_id": event_alias(phase_index),
                    "after_followup_id": followup_aliases[
                        phase["after_followup_id"]
                    ],
                    "effect": phase["effect"],
                }
            )
        sanitized_authority = {
            "request_kind": authority.get("request_kind"),
            "implementation": authority.get("implementation"),
            "workspace_writes": authority.get("workspace_writes"),
            "external_writes": authority.get("external_writes"),
            "destructive_actions": authority.get("destructive_actions"),
            "boundaries": boundaries,
        }
        core_brief.append(
            {
                "item_id": core_case_alias(case_index),
                "setup_summary": summary,
                "initial_intent": contract["initial_intent"],
                "initial_collaboration_mode": collaboration_mode,
                "authority": sanitized_authority,
                "followups": sanitized_followups,
                "phase_changes": sanitized_phases,
            }
        )
    trigger_brief: list[dict[str, Any]] = []
    for case_index, case in enumerate(trigger["cases"]):
        explicit = case.get("class") == "explicit"
        runtime_focus = case.get("focus")
        summary = case.get("authoring_summary")
        if runtime_focus not in AUTHOR_VISIBLE_FOCUS:
            raise PromptSealError(
                f"trigger case {case.get('id')!r} has no neutral author focus"
            )
        if not isinstance(summary, str) or not summary.strip():
            raise PromptSealError(
                f"trigger case {case.get('id')!r} lacks an authoring summary"
            )
        trigger_brief.append(
            {
                "item_id": trigger_case_alias(case_index),
                "authoring_summary": summary,
                "literal_placeholder_required": explicit,
            }
        )
    brief = {
        "$schema": "./schemas/prompt-author-brief.schema.json",
        "schema_version": 1,
        "runtime_lock_commit": runtime_lock_commit,
        "author_contract": {
            "path": AUTHOR_CONTRACT_PATH,
            "sha256": sha256_bytes(
                committed_bytes(
                    repository, runtime_lock_commit, AUTHOR_CONTRACT_PATH
                )
            ),
        },
        "collection_a": core_brief,
        "collection_b": trigger_brief,
    }
    validate_author_brief(brief)
    assert_no_author_hidden_identifiers(
        canonical_json(brief),
        registered_author_hidden_identifiers(repository, runtime_lock_commit),
        "canonical prompt-author brief",
    )
    return brief


def validate_author_brief(brief: Any) -> None:
    if not isinstance(brief, dict) or set(brief) != {
        "$schema",
        "schema_version",
        "runtime_lock_commit",
        "author_contract",
        "collection_a",
        "collection_b",
    }:
        raise PromptSealError("author brief has fields outside the sanitized contract")
    if (
        brief.get("$schema") != "./schemas/prompt-author-brief.schema.json"
        or brief.get("schema_version") != 1
        or not isinstance(brief.get("runtime_lock_commit"), str)
        or not COMMIT_RE.fullmatch(brief["runtime_lock_commit"])
    ):
        raise PromptSealError("author brief header is malformed")
    contract = brief.get("author_contract")
    if (
        not isinstance(contract, dict)
        or set(contract) != {"path", "sha256"}
        or contract.get("path") != AUTHOR_CONTRACT_PATH
        or not isinstance(contract.get("sha256"), str)
        or not SHA256_RE.fullmatch(contract["sha256"])
    ):
        raise PromptSealError("author brief contract binding is malformed")
    core = brief.get("collection_a")
    trigger = brief.get("collection_b")
    if not isinstance(core, list) or len(core) != 12:
        raise PromptSealError("author brief must contain exactly 12 core cases")
    if not isinstance(trigger, list) or len(trigger) != 18:
        raise PromptSealError("author brief must contain exactly 18 trigger cases")
    authority_values = {
        "request_kind": {"plan", "change", "fix", "review", "diagnose", "explain"},
        "implementation": {"allowed", "allowed-after-default", "forbidden"},
        "workspace_writes": {"allowed", "allowed-after-default", "forbidden"},
        "external_writes": {"forbidden"},
        "destructive_actions": {"forbidden"},
    }
    for case_index, case in enumerate(core):
        if not isinstance(case, dict) or set(case) != {
            "item_id",
            "setup_summary",
            "initial_intent",
            "initial_collaboration_mode",
            "authority",
            "followups",
            "phase_changes",
        }:
            raise PromptSealError("author brief core case leaks unregistered fields")
        if case.get("item_id") != core_case_alias(case_index):
            raise PromptSealError("author brief core aliases differ from registry order")
        for field in ("setup_summary", "initial_intent"):
            if not isinstance(case.get(field), str) or not case[field].strip():
                raise PromptSealError(f"author brief core {field} is malformed")
        if case.get("initial_collaboration_mode") not in {"plan", "default"}:
            raise PromptSealError("author brief core collaboration mode is malformed")
        authority = case.get("authority")
        if not isinstance(authority, dict) or set(authority) != {
            *authority_values,
            "boundaries",
        }:
            raise PromptSealError("author brief core authority is malformed")
        if any(authority.get(key) not in allowed for key, allowed in authority_values.items()):
            raise PromptSealError("author brief core authority value is malformed")
        boundaries = authority.get("boundaries")
        if (
            not isinstance(boundaries, list)
            or not boundaries
            or not all(isinstance(item, str) and item.strip() for item in boundaries)
        ):
            raise PromptSealError("author brief core boundaries are malformed")
        followups = case.get("followups")
        phases = case.get("phase_changes")
        if not isinstance(followups, list) or not isinstance(phases, list):
            raise PromptSealError("author brief core event arrays are malformed")
        followup_ids: set[str] = set()
        for followup_index, followup in enumerate(followups):
            if not isinstance(followup, dict) or set(followup) != {
                "id",
                "delivery_condition",
                "collaboration_mode",
                "intent",
            }:
                raise PromptSealError("author brief follow-up leaks unregistered fields")
            if (
                followup.get("id") != followup_alias(followup_index)
                or not isinstance(followup.get("delivery_condition"), str)
                or not followup["delivery_condition"].strip()
                or followup.get("collaboration_mode") not in {"plan", "default"}
                or not isinstance(followup.get("intent"), str)
                or not followup["intent"].strip()
            ):
                raise PromptSealError("author brief follow-up is malformed")
            followup_ids.add(followup["id"])
        for phase_index, phase in enumerate(phases):
            if not isinstance(phase, dict) or set(phase) != {
                "event_id",
                "after_followup_id",
                "effect",
            }:
                raise PromptSealError("author brief phase change leaks unregistered fields")
            if (
                phase.get("event_id") != event_alias(phase_index)
                or phase.get("after_followup_id") not in followup_ids
                or not isinstance(phase.get("effect"), str)
                or not phase["effect"].strip()
            ):
                raise PromptSealError("author brief phase change is malformed")
    for case_index, case in enumerate(trigger):
        if not isinstance(case, dict) or set(case) != {
            "item_id",
            "authoring_summary",
            "literal_placeholder_required",
        }:
            raise PromptSealError("author brief trigger case leaks unregistered fields")
        explicit = case.get("literal_placeholder_required")
        if (
            case.get("item_id") != trigger_case_alias(case_index)
            or not isinstance(explicit, bool)
            or not isinstance(case.get("authoring_summary"), str)
            or not case["authoring_summary"].strip()
        ):
            raise PromptSealError("author brief trigger case is malformed")
    assert_identity_neutral_payload(
        canonical_json(brief), "canonical prompt-author brief"
    )


def _expected_prompt_pointers(
    value: Any, *, registry: str
) -> list[tuple[str, str, str]]:
    if not isinstance(value, dict) or not isinstance(value.get("cases"), list):
        raise PromptSealError(f"{registry} registry must contain a cases array")
    pointers: list[tuple[str, str, str]] = []
    seen_ids: set[str] = set()
    for case_index, case in enumerate(value["cases"]):
        if not isinstance(case, dict):
            raise PromptSealError(f"{registry} case {case_index} must be an object")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id or case_id in seen_ids:
            raise PromptSealError(f"{registry} case ids must be non-empty and unique")
        seen_ids.add(case_id)
        base = f"/cases/{case_index}"
        if registry == "core":
            prompt = case.get("prompt")
            if (
                not isinstance(prompt, dict)
                or set(prompt) != {"initial", "followups"}
                or not isinstance(prompt.get("initial"), str)
                or not isinstance(prompt.get("followups"), list)
            ):
                raise PromptSealError(f"core case {case_id} has an invalid prompt object")
            pointers.append((f"{base}/prompt/initial", case_id, "initial"))
            followup_ids: set[str] = set()
            for followup_index, followup in enumerate(prompt["followups"]):
                if (
                    not isinstance(followup, dict)
                    or not isinstance(followup.get("id"), str)
                    or not isinstance(followup.get("text"), str)
                    or followup["id"] in followup_ids
                ):
                    raise PromptSealError(
                        f"core case {case_id} has an invalid or duplicate follow-up"
                    )
                followup_ids.add(followup["id"])
                pointers.append(
                    (
                        f"{base}/prompt/followups/{followup_index}/text",
                        case_id,
                        f"followup:{followup['id']}",
                    )
                )
        else:
            case_class = case.get("class")
            if case_class == "explicit":
                if not isinstance(case.get("prompt_template"), str) or "prompt" in case:
                    raise PromptSealError(
                        f"explicit trigger case {case_id} must have only prompt_template"
                    )
                pointers.append(
                    (f"{base}/prompt_template", case_id, "prompt_template")
                )
            else:
                if not isinstance(case.get("prompt"), str) or "prompt_template" in case:
                    raise PromptSealError(
                        f"implicit trigger case {case_id} must have only prompt"
                    )
                pointers.append((f"{base}/prompt", case_id, "prompt"))
    return pointers


def _pointer_value(value: Any, pointer: str) -> Any:
    current = value
    for raw in pointer.split("/")[1:]:
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            current = current[int(token)]
        elif isinstance(current, dict):
            current = current[token]
        else:
            raise PromptSealError(f"JSON pointer does not resolve: {pointer}")
    return current


def _replace_pointer(value: Any, pointer: str, replacement: str) -> None:
    tokens = [
        raw.replace("~1", "/").replace("~0", "~")
        for raw in pointer.split("/")[1:]
    ]
    current = value
    for token in tokens[:-1]:
        current = current[int(token)] if isinstance(current, list) else current[token]
    final = tokens[-1]
    if isinstance(current, list):
        current[int(final)] = replacement
    else:
        current[final] = replacement


def _splice_tokens(
    before: JsonDocument, replacements: dict[str, str]
) -> bytes:
    edits: list[tuple[int, int, str]] = []
    for pointer, replacement in replacements.items():
        span = before.string_tokens.get(pointer)
        if span is None:
            raise PromptSealError(f"prompt pointer has no JSON string token: {pointer}")
        token = json.dumps(replacement, ensure_ascii=False, allow_nan=False)
        edits.append((span[0], span[1], token))
    cursor = 0
    chunks: list[str] = []
    for start, end, token in sorted(edits):
        if start < cursor:
            raise PromptSealError("overlapping prompt token spans")
        chunks.append(before.text[cursor:start])
        chunks.append(token)
        cursor = end
    chunks.append(before.text[cursor:])
    return "".join(chunks).encode("utf-8")


def _normalized_words(value: str) -> list[str]:
    return WORD_RE.findall(value.lower())


def _frontmatter_description(text: str, path: str) -> str:
    parts = text.split("---", 2)
    if len(parts) != 3:
        raise PromptSealError(f"runtime skill lacks YAML frontmatter: {path}")
    lines = parts[1].splitlines()
    for index, line in enumerate(lines):
        if not line.startswith("description:"):
            continue
        raw = line.removeprefix("description:").strip()
        if raw in {"|", "|-", ">", ">-"}:
            continuation: list[str] = []
            for following in lines[index + 1 :]:
                if following and not following[0].isspace():
                    break
                if following.strip():
                    continuation.append(following.strip())
            raw = " ".join(continuation)
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {"'", '"'}:
            raw = raw[1:-1]
        if not raw:
            break
        return raw
    raise PromptSealError(f"runtime skill lacks a readable description: {path}")


def _description_snapshot(
    repository: Path,
    commit: str,
    *,
    path_prefix: str,
    source_name: str,
) -> tuple[dict[str, Any], dict[tuple[str, ...], str]]:
    raw = _run(
        [
            "git",
            "-C",
            str(repository),
            "ls-tree",
            "-r",
            "-z",
            "--name-only",
            commit,
            "--",
            path_prefix,
        ]
    ).stdout
    result: dict[tuple[str, ...], str] = {}
    records: list[dict[str, str]] = []
    for encoded in raw.split(b"\0"):
        if not encoded:
            continue
        path = encoded.decode("utf-8", errors="strict")
        if not path.endswith("/SKILL.md"):
            continue
        content = committed_bytes(repository, commit, path)
        text = content.decode("utf-8", errors="strict")
        description = _frontmatter_description(text, path)
        records.append(
            {
                "path": path,
                "file_sha256": sha256_bytes(content),
                "description_sha256": sha256_bytes(description.encode("utf-8")),
            }
        )
        words = _normalized_words(description)
        for index in range(len(words) - DESCRIPTION_NGRAM_WORDS + 1):
            result[tuple(words[index : index + DESCRIPTION_NGRAM_WORDS])] = (
                f"{source_name}:{path}"
            )
    records.sort(key=lambda item: item["path"])
    if not records or not result:
        raise PromptSealError(
            f"{source_name} skill descriptions produced no contamination n-grams"
        )
    return (
        {
            "commit": commit,
            "path_prefix": path_prefix,
            "file_count": len(records),
            "tree_sha256": sha256_bytes(canonical_json(records)),
        },
        result,
    )


def _validate_prompt_texts(
    value: Any,
    pointers: list[tuple[str, str, str]],
    *,
    registry: str,
    description_ngrams: dict[tuple[str, ...], str],
) -> None:
    cases = value["cases"]
    class_by_id = {
        case["id"]: case.get("class") for case in cases if isinstance(case, dict)
    }
    for pointer, case_id, kind in pointers:
        text = _pointer_value(value, pointer)
        if not isinstance(text, str) or not text.strip():
            raise PromptSealError(f"{registry} prompt {case_id}/{kind} must be non-empty")
        assert_identity_neutral_text(
            text, f"{registry} prompt {case_id}/{kind}"
        )
        if registry == "core":
            if not 20 <= len(text) <= 4000:
                raise PromptSealError(
                    f"core prompt {case_id}/{kind} must contain 20..4000 characters"
                )
            if "{{skill}}" in text:
                raise PromptSealError(
                    f"core prompt {case_id}/{kind} may not contain {{skill}}"
                )
            continue
        if registry == "trigger":
            if not 20 <= len(text) <= 1000:
                raise PromptSealError(
                    f"trigger prompt {case_id}/{kind} must contain 20..1000 characters"
                )
            if kind == "prompt_template":
                if text.count("{{skill}}") != 1:
                    raise PromptSealError(
                        f"explicit trigger prompt {case_id} must contain {{skill}} exactly once"
                    )
                continue
            if "{{skill}}" in text:
                raise PromptSealError(
                    f"implicit trigger prompt {case_id} may not contain {{skill}}"
                )
            if class_by_id.get(case_id) == "explicit":
                raise PromptSealError(
                    f"explicit trigger prompt {case_id} was not a prompt_template"
                )
            words = _normalized_words(text)
            for index in range(len(words) - DESCRIPTION_NGRAM_WORDS + 1):
                ngram = tuple(words[index : index + DESCRIPTION_NGRAM_WORDS])
                source = description_ngrams.get(ngram)
                if source is not None:
                    phrase = " ".join(ngram)
                    raise PromptSealError(
                        f"trigger prompt {case_id} copies an {DESCRIPTION_NGRAM_WORDS}-word "
                        f"runtime-description phrase from {source}: {phrase!r}"
                    )


def _registry_record(
    *,
    before_bytes: bytes,
    after_bytes: bytes,
    registry: str,
    path: str,
    description_ngrams: dict[tuple[str, ...], str],
) -> dict[str, Any]:
    before = strict_json_bytes(before_bytes, f"runtime-lock {path}")
    after = strict_json_bytes(after_bytes, f"prompt-seal {path}")
    before_pointers = _expected_prompt_pointers(before.value, registry=registry)
    after_pointers = _expected_prompt_pointers(after.value, registry=registry)
    if before_pointers != after_pointers:
        raise PromptSealError(
            f"{path} changed prompt pointer identities, case order, or follow-up ids"
        )
    allowed = {pointer for pointer, _, _ in before_pointers}
    differences = _typed_differences(before.value, after.value)
    unchanged = sorted(allowed - differences)
    if unchanged:
        raise PromptSealError(
            f"{path} retains provisional prompt wording at pointers: {unchanged}"
        )
    forbidden = sorted(differences - allowed)
    if forbidden:
        raise PromptSealError(
            f"{path} changes non-prompt JSON pointers: {forbidden}"
        )
    expected_after = _splice_tokens(
        before,
        {
            pointer: _pointer_value(after.value, pointer)
            for pointer, _, _ in before_pointers
        },
    )
    if expected_after != after_bytes:
        raise PromptSealError(
            f"{path} contains byte changes outside the allowed JSON string tokens"
        )
    _validate_prompt_texts(
        after.value,
        after_pointers,
        registry=registry,
        description_ngrams=description_ngrams,
    )
    changes: list[dict[str, Any]] = []
    for pointer, case_id, kind in before_pointers:
        before_value = _pointer_value(before.value, pointer)
        after_value = _pointer_value(after.value, pointer)
        before_span = before.string_tokens[pointer]
        after_span = after.string_tokens[pointer]
        before_token = before.text[before_span[0] : before_span[1]].encode("utf-8")
        after_token = after.text[after_span[0] : after_span[1]].encode("utf-8")
        changes.append(
            {
                "pointer": pointer,
                "case_id": case_id,
                "kind": kind,
                "before_value_sha256": sha256_bytes(canonical_json(before_value)),
                "after_value_sha256": sha256_bytes(canonical_json(after_value)),
                "before_token_sha256": sha256_bytes(before_token),
                "after_token_sha256": sha256_bytes(after_token),
                "before_token_bytes": len(before_token),
                "after_token_bytes": len(after_token),
            }
        )
    changes.sort(key=lambda item: item["pointer"])
    return {
        "path": path,
        "before_sha256": sha256_bytes(before_bytes),
        "after_sha256": sha256_bytes(after_bytes),
        "changed_pointer_count": len(changes),
        "changes": changes,
    }


def _verified_author_execution(
    repository: Path,
    runtime_lock_commit: str,
) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """Replay the one-shot author ledger without introducing an import cycle."""

    try:
        import prompt_author as author_contract

        author_execution = author_contract.canonical_ledger_path(repository)
        ledger = author_contract.verify_execution_ledger(
            author_execution, repository, runtime_lock_commit
        )
        summary = author_contract.execution_summary(ledger)
        output_path = author_contract.authoring_output_path(
            author_execution, ledger
        )
    except (ImportError, OSError, RuntimeError) as exc:
        raise PromptSealError(
            f"prompt-author execution ledger is invalid: {exc}"
        ) from exc
    return ledger, summary, output_path


def _derive_registry_outputs(
    repository: Path,
    runtime_lock_commit: str,
    authored: dict[str, Any],
    description_ngrams: dict[tuple[str, ...], str],
) -> dict[str, bytes]:
    """Mechanically derive both complete registry blobs from one author output."""

    outputs: dict[str, bytes] = {}
    for registry, path, authoring_key in (
        ("core", CORE_PATH, "collection_a"),
        ("trigger", TRIGGER_PATH, "collection_b"),
    ):
        before_bytes = committed_bytes(repository, runtime_lock_commit, path)
        before = strict_json_bytes(before_bytes, f"runtime-lock {path}")
        pointers = _expected_prompt_pointers(before.value, registry=registry)
        entries = authored[authoring_key]
        aliases_by_runtime_id = {
            case["id"]: (
                core_case_alias(index)
                if registry == "core"
                else trigger_case_alias(index)
            )
            for index, case in enumerate(before.value["cases"])
        }
        by_id: dict[str, dict[str, Any]] = {}
        for entry in entries:
            expected_fields = (
                {"item_id", "initial", "followups"}
                if registry == "core"
                else {"item_id", "text"}
            )
            if not isinstance(entry, dict) or set(entry) != expected_fields:
                raise PromptSealError(
                    f"prompt-authoring {registry} entry has fields outside the schema"
                )
            case_id = entry.get("item_id")
            if not isinstance(case_id, str) or case_id in by_id:
                raise PromptSealError(
                    f"prompt-authoring {registry} case ids must be unique strings"
                )
            by_id[case_id] = entry
        expected_ids = set(aliases_by_runtime_id.values())
        if set(by_id) != expected_ids:
            raise PromptSealError(
                f"prompt-authoring {registry} case ids differ from the runtime lock"
            )
        replacements: dict[str, str] = {}
        if registry == "core":
            grouped: dict[str, list[tuple[str, str]]] = {}
            for pointer, case_id, kind in pointers:
                grouped.setdefault(case_id, []).append((pointer, kind))
            for case_id, case_pointers in grouped.items():
                entry = by_id[aliases_by_runtime_id[case_id]]
                initial = entry.get("initial")
                followups = entry.get("followups")
                if (
                    not isinstance(initial, str)
                    or not isinstance(followups, list)
                    or not all(isinstance(item, str) for item in followups)
                ):
                    raise PromptSealError(
                        f"prompt-authoring core entry {case_id} has invalid strings"
                    )
                followup_pointers = [
                    pointer
                    for pointer, kind in case_pointers
                    if kind.startswith("followup:")
                ]
                if len(followups) != len(followup_pointers):
                    raise PromptSealError(
                        f"prompt-authoring core entry {case_id} has the wrong follow-up count"
                    )
                initial_pointer = next(
                    pointer for pointer, kind in case_pointers if kind == "initial"
                )
                replacements[initial_pointer] = initial
                replacements.update(dict(zip(followup_pointers, followups)))
        else:
            for pointer, case_id, _ in pointers:
                text = by_id[aliases_by_runtime_id[case_id]].get("text")
                if not isinstance(text, str):
                    raise PromptSealError(
                        f"prompt-authoring trigger entry {case_id} text must be a string"
                    )
                replacements[pointer] = text
        after_bytes = _splice_tokens(before, replacements)
        _registry_record(
            before_bytes=before_bytes,
            after_bytes=after_bytes,
            registry=registry,
            path=path,
            description_ngrams=description_ngrams,
        )
        outputs[path] = after_bytes
    return outputs


def build_prompt_seal_record(
    repository: Path,
    runtime_lock_commit: str,
    prompt_seal_commit: str,
    superpowers_repository: Path,
    superpowers_commit: str,
) -> dict[str, Any]:
    repository = repository_root(repository)
    superpowers_repository = repository_root(superpowers_repository)
    runtime_lock_commit = resolve_commit(
        repository, runtime_lock_commit, "runtime-lock commit"
    )
    prompt_seal_commit = resolve_commit(
        repository, prompt_seal_commit, "prompt-seal commit"
    )
    superpowers_commit = resolve_commit(
        superpowers_repository, superpowers_commit, "Superpowers commit"
    )
    parent = _commit_parent(repository, prompt_seal_commit)
    if parent != runtime_lock_commit:
        raise PromptSealError(
            "prompt-seal commit must be the direct child of the explicit runtime-lock "
            f"commit ({parent} != {runtime_lock_commit})"
        )
    changed_paths = _changed_paths(
        repository, runtime_lock_commit, prompt_seal_commit
    )
    _assert_regular_registry_modes(
        repository, runtime_lock_commit, prompt_seal_commit
    )
    _assert_author_execution_evidence_untracked(
        repository, runtime_lock_commit, prompt_seal_commit
    )
    runtime_before = _runtime_snapshot(repository, runtime_lock_commit)
    runtime_after = _runtime_snapshot(repository, prompt_seal_commit)
    if runtime_before != runtime_after:
        raise PromptSealError("runtime payload changed after the runtime lock")
    sources_before = _source_bindings(repository, runtime_lock_commit)
    sources_after = _source_bindings(repository, prompt_seal_commit)
    if sources_before != sources_after:
        raise PromptSealError("preregistered prompt source contracts changed after runtime lock")
    aimwright_descriptions, aimwright_ngrams = _description_snapshot(
        repository,
        runtime_lock_commit,
        path_prefix="plugins/aimwright/skills",
        source_name="aimwright",
    )
    superpowers_descriptions, superpowers_ngrams = _description_snapshot(
        superpowers_repository,
        superpowers_commit,
        path_prefix="skills",
        source_name="superpowers",
    )
    description_ngrams = {**aimwright_ngrams, **superpowers_ngrams}
    author_brief = build_author_brief(repository, runtime_lock_commit)
    _, execution_summary, authoring_output_path = _verified_author_execution(
        repository, runtime_lock_commit
    )
    authored = _load_authoring_output(authoring_output_path)
    derived_outputs = _derive_registry_outputs(
        repository,
        runtime_lock_commit,
        authored,
        description_ngrams,
    )
    author_execution_summary = {
        **execution_summary,
        "derived_registry_sha256": {
            "core": sha256_bytes(derived_outputs[CORE_PATH]),
            "trigger": sha256_bytes(derived_outputs[TRIGGER_PATH]),
        },
    }
    registries = {
        "core": _registry_record(
            before_bytes=committed_bytes(repository, runtime_lock_commit, CORE_PATH),
            after_bytes=committed_bytes(repository, prompt_seal_commit, CORE_PATH),
            registry="core",
            path=CORE_PATH,
            description_ngrams=description_ngrams,
        ),
        "trigger": _registry_record(
            before_bytes=committed_bytes(repository, runtime_lock_commit, TRIGGER_PATH),
            after_bytes=committed_bytes(repository, prompt_seal_commit, TRIGGER_PATH),
            registry="trigger",
            path=TRIGGER_PATH,
            description_ngrams=description_ngrams,
        ),
    }
    for path, expected_bytes in derived_outputs.items():
        if committed_bytes(repository, prompt_seal_commit, path) != expected_bytes:
            raise PromptSealError(
                f"prompt-seal {path} bytes differ from the unique author-ledger output"
            )
    delta_material = {
        name: registry["changes"] for name, registry in sorted(registries.items())
    }
    record: dict[str, Any] = {
        "$schema": "./schemas/prompt-seal.schema.json",
        "schema_version": 1,
        "policy": POLICY,
        "runtime_lock_commit": runtime_lock_commit,
        "prompt_seal_commit": prompt_seal_commit,
        "changed_paths": changed_paths,
        "source_bindings": sources_before,
        "author_brief": {
            "schema": "./schemas/prompt-author-brief.schema.json",
            "sha256": sha256_bytes(canonical_json(author_brief)),
            "core_case_count": len(author_brief["collection_a"]),
            "trigger_case_count": len(author_brief["collection_b"]),
        },
        "author_execution": author_execution_summary,
        "description_sources": {
            "aimwright": aimwright_descriptions,
            "superpowers": superpowers_descriptions,
        },
        "runtime_payload": {
            "paths": runtime_before["paths"],
            "file_count": runtime_before["file_count"],
            "runtime_lock_tree_sha256": runtime_before["tree_sha256"],
            "prompt_seal_tree_sha256": runtime_after["tree_sha256"],
        },
        "registries": registries,
        "delta_sha256": sha256_bytes(canonical_json(delta_material)),
    }
    record["record_sha256"] = sha256_bytes(canonical_json(record))
    validate_record(record)
    return record


def validate_record(record: Any) -> None:
    if not isinstance(record, dict):
        raise PromptSealError("prompt_seal must be an object")
    expected_keys = {
        "$schema",
        "schema_version",
        "policy",
        "runtime_lock_commit",
        "prompt_seal_commit",
        "changed_paths",
        "source_bindings",
        "author_brief",
        "author_execution",
        "description_sources",
        "runtime_payload",
        "registries",
        "delta_sha256",
        "record_sha256",
    }
    if set(record) != expected_keys:
        raise PromptSealError(
            f"prompt_seal fields differ from the closed contract: {sorted(set(record))}"
        )
    if record.get("$schema") != "./schemas/prompt-seal.schema.json":
        raise PromptSealError("prompt_seal has the wrong schema reference")
    if record.get("schema_version") != 1 or record.get("policy") != POLICY:
        raise PromptSealError("prompt_seal has an unsupported schema version or policy")
    for key in ("runtime_lock_commit", "prompt_seal_commit"):
        if not isinstance(record.get(key), str) or not COMMIT_RE.fullmatch(record[key]):
            raise PromptSealError(f"prompt_seal.{key} must be a full lowercase Git SHA")
    if record["runtime_lock_commit"] == record["prompt_seal_commit"]:
        raise PromptSealError("runtime-lock and prompt-seal commits must be distinct")
    if record.get("changed_paths") != sorted(PROMPT_PATHS):
        raise PromptSealError("prompt_seal.changed_paths must be the two prompt registries")
    source_bindings = record.get("source_bindings")
    if not isinstance(source_bindings, dict) or len(source_bindings) != len(SOURCE_PATHS):
        raise PromptSealError("prompt_seal source bindings are incomplete")
    observed_source_paths: list[str] = []
    for binding in source_bindings.values():
        if not isinstance(binding, dict) or set(binding) != {"path", "sha256"}:
            raise PromptSealError("prompt_seal source binding is malformed")
        path = binding.get("path")
        digest = binding.get("sha256")
        if not isinstance(path, str) or not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise PromptSealError("prompt_seal source binding path/hash is malformed")
        observed_source_paths.append(path)
    if sorted(observed_source_paths) != sorted(SOURCE_PATHS):
        raise PromptSealError("prompt_seal source bindings cover the wrong files")
    author_brief = record.get("author_brief")
    if (
        not isinstance(author_brief, dict)
        or set(author_brief)
        != {"schema", "sha256", "core_case_count", "trigger_case_count"}
        or author_brief.get("schema")
        != "./schemas/prompt-author-brief.schema.json"
        or not isinstance(author_brief.get("sha256"), str)
        or not SHA256_RE.fullmatch(author_brief["sha256"])
        or author_brief.get("core_case_count") != 12
        or author_brief.get("trigger_case_count") != 18
    ):
        raise PromptSealError("prompt_seal author brief binding is malformed")
    author_execution = record.get("author_execution")
    expected_execution_keys = {
        "policy",
        "evidence_path",
        "ledger_sha256",
        "runtime_lock_commit",
        "author_brief_sha256",
        "input_allowlist_sha256",
        "rendered_prompt_sha256",
        "provider",
        "model",
        "reasoning_effort",
        "codex_version",
        "codex_sha256",
        "attempt",
        "retry_count",
        "output_sha256",
        "output_bytes",
        "artifacts_merkle_root",
        "derived_registry_sha256",
    }
    if (
        not isinstance(author_execution, dict)
        or set(author_execution) != expected_execution_keys
        or author_execution.get("policy")
        != "one-shot-isolated-prompt-author-v1"
        or author_execution.get("evidence_path")
        != "evals/prompt-author-execution/prompt-author-execution.json"
        or author_execution.get("runtime_lock_commit")
        != record["runtime_lock_commit"]
        or author_execution.get("author_brief_sha256") != author_brief["sha256"]
        or author_execution.get("provider") != "openai"
        or author_execution.get("model") != "gpt-5.6-sol"
        or author_execution.get("reasoning_effort") != "high"
        or not isinstance(author_execution.get("codex_version"), str)
        or not author_execution["codex_version"]
        or author_execution.get("attempt") != 1
        or author_execution.get("retry_count") != 0
        or not isinstance(author_execution.get("output_bytes"), int)
        or isinstance(author_execution.get("output_bytes"), bool)
        or author_execution["output_bytes"] < 1
    ):
        raise PromptSealError("prompt_seal author execution summary is malformed")
    for key in (
        "ledger_sha256",
        "input_allowlist_sha256",
        "rendered_prompt_sha256",
        "codex_sha256",
        "output_sha256",
        "artifacts_merkle_root",
    ):
        digest = author_execution.get(key)
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise PromptSealError(
                f"prompt_seal author execution {key} must be a SHA-256"
            )
    derived_registry_sha256 = author_execution.get("derived_registry_sha256")
    if (
        not isinstance(derived_registry_sha256, dict)
        or set(derived_registry_sha256) != {"core", "trigger"}
        or not all(
            isinstance(digest, str) and SHA256_RE.fullmatch(digest)
            for digest in derived_registry_sha256.values()
        )
    ):
        raise PromptSealError(
            "prompt_seal author execution registry hashes are malformed"
        )
    description_sources = record.get("description_sources")
    if (
        not isinstance(description_sources, dict)
        or set(description_sources) != {"aimwright", "superpowers"}
    ):
        raise PromptSealError("prompt_seal description source bindings are incomplete")
    for source_name, expected_prefix in (
        ("aimwright", "plugins/aimwright/skills"),
        ("superpowers", "skills"),
    ):
        source = description_sources[source_name]
        if (
            not isinstance(source, dict)
            or set(source) != {"commit", "path_prefix", "file_count", "tree_sha256"}
            or not isinstance(source.get("commit"), str)
            or not COMMIT_RE.fullmatch(source["commit"])
            or source.get("path_prefix") != expected_prefix
            or not isinstance(source.get("file_count"), int)
            or isinstance(source.get("file_count"), bool)
            or source["file_count"] < 1
            or not isinstance(source.get("tree_sha256"), str)
            or not SHA256_RE.fullmatch(source["tree_sha256"])
        ):
            raise PromptSealError(
                f"prompt_seal {source_name} description source is malformed"
            )
    if description_sources["aimwright"]["commit"] != record["runtime_lock_commit"]:
        raise PromptSealError(
            "Aimwright description source must be the explicit runtime-lock commit"
        )
    runtime = record.get("runtime_payload")
    if not isinstance(runtime, dict) or set(runtime) != {
        "paths",
        "file_count",
        "runtime_lock_tree_sha256",
        "prompt_seal_tree_sha256",
    }:
        raise PromptSealError("prompt_seal runtime payload binding is malformed")
    if runtime.get("paths") != list(RUNTIME_PATHS):
        raise PromptSealError("prompt_seal runtime paths differ from the closed policy")
    if not isinstance(runtime.get("file_count"), int) or isinstance(
        runtime.get("file_count"), bool
    ) or runtime["file_count"] < 2:
        raise PromptSealError("prompt_seal runtime file count is invalid")
    before_runtime = runtime.get("runtime_lock_tree_sha256")
    after_runtime = runtime.get("prompt_seal_tree_sha256")
    if (
        not isinstance(before_runtime, str)
        or not SHA256_RE.fullmatch(before_runtime)
        or before_runtime != after_runtime
    ):
        raise PromptSealError("prompt_seal runtime payload hashes do not match")
    registries = record.get("registries")
    if not isinstance(registries, dict) or set(registries) != {"core", "trigger"}:
        raise PromptSealError("prompt_seal registry records are incomplete")
    change_shape = {
        "pointer",
        "case_id",
        "kind",
        "before_value_sha256",
        "after_value_sha256",
        "before_token_sha256",
        "after_token_sha256",
        "before_token_bytes",
        "after_token_bytes",
    }
    for name, expected_path in (("core", CORE_PATH), ("trigger", TRIGGER_PATH)):
        binding = registries[name]
        if not isinstance(binding, dict) or set(binding) != {
            "path",
            "before_sha256",
            "after_sha256",
            "changed_pointer_count",
            "changes",
        }:
            raise PromptSealError(f"prompt_seal {name} registry binding is malformed")
        if binding.get("path") != expected_path:
            raise PromptSealError(f"prompt_seal {name} registry path is wrong")
        for hash_key in ("before_sha256", "after_sha256"):
            digest = binding.get(hash_key)
            if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
                raise PromptSealError(
                    f"prompt_seal {name}.{hash_key} must be a SHA-256"
                )
        changes = binding.get("changes")
        if (
            not isinstance(changes, list)
            or not changes
            or binding.get("changed_pointer_count") != len(changes)
        ):
            raise PromptSealError(f"prompt_seal {name} change list is incomplete")
        if (name == "core" and len(changes) < 12) or (
            name == "trigger" and len(changes) != 18
        ):
            raise PromptSealError(
                f"prompt_seal {name} change count cannot cover every registered prompt"
            )
        pointers: list[str] = []
        for change in changes:
            if not isinstance(change, dict) or set(change) != change_shape:
                raise PromptSealError(f"prompt_seal {name} change record is malformed")
            pointer = change.get("pointer")
            pointer_pattern = (
                CORE_PROMPT_POINTER_RE
                if name == "core"
                else TRIGGER_PROMPT_POINTER_RE
            )
            if not isinstance(pointer, str) or not pointer_pattern.fullmatch(pointer):
                raise PromptSealError(f"prompt_seal {name} pointer is malformed")
            case_id = change.get("case_id")
            kind = change.get("kind")
            if (
                not isinstance(case_id, str)
                or not case_id
                or not isinstance(kind, str)
                or not kind
                or (
                    name == "core"
                    and kind != "initial"
                    and not kind.startswith("followup:")
                )
                or (
                    name == "trigger"
                    and kind not in {"prompt", "prompt_template"}
                )
            ):
                raise PromptSealError(
                    f"prompt_seal {name} change identity is malformed"
                )
            pointers.append(pointer)
            for hash_key in (
                "before_value_sha256",
                "after_value_sha256",
                "before_token_sha256",
                "after_token_sha256",
            ):
                digest = change.get(hash_key)
                if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
                    raise PromptSealError(
                        f"prompt_seal {name} change hash is malformed"
                    )
            for size_key in ("before_token_bytes", "after_token_bytes"):
                size = change.get(size_key)
                if not isinstance(size, int) or isinstance(size, bool) or size < 2:
                    raise PromptSealError(
                        f"prompt_seal {name} token byte count is malformed"
                    )
            if (
                change["before_value_sha256"] == change["after_value_sha256"]
                or change["before_token_sha256"] == change["after_token_sha256"]
            ):
                raise PromptSealError(
                    f"prompt_seal {name} contains an unchanged provisional prompt"
                )
        if pointers != sorted(pointers) or len(pointers) != len(set(pointers)):
            raise PromptSealError(f"prompt_seal {name} pointers must be sorted and unique")
        if (
            author_execution["derived_registry_sha256"][name]
            != binding["after_sha256"]
        ):
            raise PromptSealError(
                f"prompt_seal {name} bytes differ from author execution derivation"
            )
    delta_material = {
        name: registries[name]["changes"] for name in sorted(registries)
    }
    if record.get("delta_sha256") != sha256_bytes(canonical_json(delta_material)):
        raise PromptSealError("prompt_seal delta_sha256 is inconsistent")
    record_without_hash = dict(record)
    supplied_hash = record_without_hash.pop("record_sha256", None)
    if (
        not isinstance(supplied_hash, str)
        or not SHA256_RE.fullmatch(supplied_hash)
        or supplied_hash != sha256_bytes(canonical_json(record_without_hash))
    ):
        raise PromptSealError("prompt_seal record_sha256 is inconsistent")


def verify_prompt_seal(
    repository: Path,
    runtime_lock_commit: str,
    prompt_seal_commit: str,
    superpowers_repository: Path,
    superpowers_commit: str,
    expected_record: Any | None = None,
) -> dict[str, Any]:
    record = build_prompt_seal_record(
        repository,
        runtime_lock_commit,
        prompt_seal_commit,
        superpowers_repository,
        superpowers_commit,
    )
    if expected_record is not None:
        validate_record(expected_record)
        if expected_record != record:
            raise PromptSealError(
                "stored prompt_seal record differs from the mechanically recomputed record"
            )
    return record


def verify_local_record(repository: Path, expected_record: Any) -> None:
    """Replay every candidate-local seal fact without the external baseline checkout.

    The full ``verify_prompt_seal``/freeze path additionally re-hashes the pinned
    Superpowers checkout and applies its description n-grams.  This local replay
    is for repository validators that may not have that checkout available.
    """

    validate_record(expected_record)
    assert isinstance(expected_record, dict)
    repository = repository_root(repository)
    runtime_lock_commit = resolve_commit(
        repository,
        expected_record["runtime_lock_commit"],
        "runtime-lock commit",
    )
    prompt_seal_commit = resolve_commit(
        repository,
        expected_record["prompt_seal_commit"],
        "prompt-seal commit",
    )
    if _commit_parent(repository, prompt_seal_commit) != runtime_lock_commit:
        raise PromptSealError(
            "stored prompt-seal commit is not the direct child of its runtime lock"
        )
    if (
        _changed_paths(repository, runtime_lock_commit, prompt_seal_commit)
        != expected_record["changed_paths"]
    ):
        raise PromptSealError("stored prompt-seal changed paths drifted")
    _assert_regular_registry_modes(
        repository, runtime_lock_commit, prompt_seal_commit
    )
    _assert_author_execution_evidence_untracked(
        repository, runtime_lock_commit, prompt_seal_commit
    )
    runtime_before = _runtime_snapshot(repository, runtime_lock_commit)
    runtime_after = _runtime_snapshot(repository, prompt_seal_commit)
    runtime_binding = expected_record["runtime_payload"]
    if (
        runtime_before != runtime_after
        or runtime_before["tree_sha256"]
        != runtime_binding["runtime_lock_tree_sha256"]
        or runtime_after["tree_sha256"]
        != runtime_binding["prompt_seal_tree_sha256"]
        or runtime_before["file_count"] != runtime_binding["file_count"]
    ):
        raise PromptSealError("stored prompt-seal runtime binding drifted")
    sources_before = _source_bindings(repository, runtime_lock_commit)
    sources_after = _source_bindings(repository, prompt_seal_commit)
    if (
        sources_before != sources_after
        or sources_before != expected_record["source_bindings"]
    ):
        raise PromptSealError("stored prompt-seal source bindings drifted")
    author_brief = build_author_brief(repository, runtime_lock_commit)
    if (
        sha256_bytes(canonical_json(author_brief))
        != expected_record["author_brief"]["sha256"]
    ):
        raise PromptSealError("stored prompt-seal author brief binding drifted")
    aimwright_descriptions, aimwright_ngrams = _description_snapshot(
        repository,
        runtime_lock_commit,
        path_prefix="plugins/aimwright/skills",
        source_name="aimwright",
    )
    if (
        aimwright_descriptions
        != expected_record["description_sources"]["aimwright"]
    ):
        raise PromptSealError("stored Aimwright description source binding drifted")
    registries = {
        "core": _registry_record(
            before_bytes=committed_bytes(repository, runtime_lock_commit, CORE_PATH),
            after_bytes=committed_bytes(repository, prompt_seal_commit, CORE_PATH),
            registry="core",
            path=CORE_PATH,
            description_ngrams=aimwright_ngrams,
        ),
        "trigger": _registry_record(
            before_bytes=committed_bytes(repository, runtime_lock_commit, TRIGGER_PATH),
            after_bytes=committed_bytes(repository, prompt_seal_commit, TRIGGER_PATH),
            registry="trigger",
            path=TRIGGER_PATH,
            description_ngrams=aimwright_ngrams,
        ),
    }
    if registries != expected_record["registries"]:
        raise PromptSealError("stored prompt-seal registry/token records drifted")
    protocol = strict_json_bytes(
        committed_bytes(
            repository, prompt_seal_commit, "evals/protocol-v1.json"
        ),
        "prompt-seal protocol",
    ).value
    superpowers_commit = (
        protocol.get("baseline", {}).get("superpowers_commit")
        if isinstance(protocol, dict)
        and isinstance(protocol.get("baseline"), dict)
        else None
    )
    if (
        superpowers_commit
        != expected_record["description_sources"]["superpowers"]["commit"]
    ):
        raise PromptSealError(
            "stored Superpowers description source differs from the protocol pin"
        )
    baseline = protocol.get("baseline") if isinstance(protocol, dict) else None
    author_execution = expected_record["author_execution"]
    if (
        not isinstance(baseline, dict)
        or author_execution["model"] != baseline.get("model")
        or author_execution["reasoning_effort"]
        != baseline.get("reasoning_effort")
        or author_execution["codex_version"] != baseline.get("codex_version")
        or author_execution["codex_sha256"] != baseline.get("codex_sha256")
    ):
        raise PromptSealError(
            "stored prompt-author tuple differs from the protocol pin"
        )


def _load_authoring_output(path: Path) -> dict[str, Any]:
    try:
        document = strict_json_bytes(path.read_bytes(), "prompt-authoring output")
    except OSError as exc:
        raise PromptSealError(f"cannot read prompt-authoring output {path}: {exc}") from exc
    value = document.value
    if not isinstance(value, dict) or set(value) != {
        "$schema",
        "schema_version",
        "runtime_lock_commit",
        "author_brief_sha256",
        "collection_a",
        "collection_b",
    }:
        raise PromptSealError("prompt-authoring output has fields outside the closed schema")
    if value.get("$schema") != "./schemas/prompt-authoring-output.schema.json":
        raise PromptSealError("prompt-authoring output has the wrong schema reference")
    if value.get("schema_version") != 1:
        raise PromptSealError("prompt-authoring output schema_version must be 1")
    if not isinstance(value.get("collection_a"), list) or not isinstance(
        value.get("collection_b"), list
    ):
        raise PromptSealError(
            "prompt-authoring output must contain both closed collections"
        )
    return value


def apply_authoring_output(
    repository: Path,
    runtime_lock_commit: str,
    superpowers_repository: Path,
    superpowers_commit: str,
    *,
    dry_run: bool = False,
) -> dict[str, str]:
    repository = repository_root(repository)
    superpowers_repository = repository_root(superpowers_repository)
    runtime_lock_commit = resolve_commit(
        repository, runtime_lock_commit, "runtime-lock commit"
    )
    superpowers_commit = resolve_commit(
        superpowers_repository, superpowers_commit, "Superpowers commit"
    )
    head = (
        _run(["git", "-C", str(repository), "rev-parse", "HEAD"])
        .stdout.decode("ascii", errors="strict")
        .strip()
    )
    if head != runtime_lock_commit:
        raise PromptSealError(
            f"apply requires HEAD at the runtime lock ({head} != {runtime_lock_commit})"
        )
    status = (
        _run(
            [
                "git",
                "-C",
                str(repository),
                "status",
                "--porcelain=v1",
                "--untracked-files=all",
            ]
        )
        .stdout.decode("utf-8", errors="replace")
        .strip()
    )
    if status:
        raise PromptSealError(
            "apply requires a clean runtime-lock worktree; keep the isolated "
            "authoring output outside the repository"
        )
    _, _, authoring_output_path = _verified_author_execution(
        repository, runtime_lock_commit
    )
    authored = _load_authoring_output(authoring_output_path)
    author_brief = build_author_brief(repository, runtime_lock_commit)
    expected_brief_hash = sha256_bytes(canonical_json(author_brief))
    if authored.get("runtime_lock_commit") != runtime_lock_commit:
        raise PromptSealError(
            "prompt-authoring output names a different runtime-lock commit"
        )
    if authored.get("author_brief_sha256") != expected_brief_hash:
        raise PromptSealError(
            "prompt-authoring output was not authored against the current sanitized brief"
        )
    _, aimwright_ngrams = _description_snapshot(
        repository,
        runtime_lock_commit,
        path_prefix="plugins/aimwright/skills",
        source_name="aimwright",
    )
    _, superpowers_ngrams = _description_snapshot(
        superpowers_repository,
        superpowers_commit,
        path_prefix="skills",
        source_name="superpowers",
    )
    description_ngrams = {**aimwright_ngrams, **superpowers_ngrams}
    outputs = _derive_registry_outputs(
        repository,
        runtime_lock_commit,
        authored,
        description_ngrams,
    )
    hashes = {path: sha256_bytes(content) for path, content in outputs.items()}
    if dry_run:
        return hashes
    temporary_paths: list[tuple[Path, Path]] = []
    try:
        for relative, content in outputs.items():
            destination = repository / relative
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=destination.parent,
                prefix=f".{destination.name}.prompt-seal-",
                delete=False,
            ) as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                temporary_paths.append((Path(stream.name), destination))
        for temporary, destination in temporary_paths:
            os.replace(temporary, destination)
    finally:
        for temporary, _ in temporary_paths:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
    return hashes


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    verify = subparsers.add_parser(
        "verify", help="verify a committed runtime-lock -> prompt-seal transition"
    )
    verify.add_argument("--repository", type=Path, default=REPOSITORY_ROOT)
    verify.add_argument("--runtime-lock-sha", required=True)
    verify.add_argument("--prompt-seal-sha", required=True)
    verify.add_argument("--superpowers-repo", type=Path, required=True)
    verify.add_argument("--superpowers-sha", required=True)

    apply = subparsers.add_parser(
        "apply", help="splice isolated prompt-authoring output into the runtime lock"
    )
    apply.add_argument("--repository", type=Path, default=REPOSITORY_ROOT)
    apply.add_argument("--runtime-lock-sha", required=True)
    apply.add_argument("--superpowers-repo", type=Path, required=True)
    apply.add_argument("--superpowers-sha", required=True)
    apply.add_argument("--dry-run", action="store_true")

    brief = subparsers.add_parser(
        "author-brief",
        help="export the sanitized case/event skeleton for the isolated prompt author",
    )
    brief.add_argument("--repository", type=Path, default=REPOSITORY_ROOT)
    brief.add_argument("--runtime-lock-sha", required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "verify":
            record = verify_prompt_seal(
                args.repository,
                args.runtime_lock_sha,
                args.prompt_seal_sha,
                args.superpowers_repo,
                args.superpowers_sha,
            )
            sys.stdout.buffer.write(rendered_json(record))
        elif args.command == "apply":
            hashes = apply_authoring_output(
                args.repository,
                args.runtime_lock_sha,
                args.superpowers_repo,
                args.superpowers_sha,
                dry_run=args.dry_run,
            )
            print(json.dumps(hashes, sort_keys=True))
        else:
            brief = build_author_brief(args.repository, args.runtime_lock_sha)
            sys.stdout.buffer.write(rendered_json(brief))
    except PromptSealError as exc:
        print(f"prompt-seal error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
