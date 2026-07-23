#!/usr/bin/env python3
"""Build the closed Codex permission profiles used by scored model turns."""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable


PROFILE_LAYER = "software-agent-evaluation-permissions"
PLAN_PROFILE = "eval_plan"
DEFAULT_PROFILE = "eval_default"
AUTHOR_PROFILE_LAYER = "software-agent-author-readonly-permissions"
AUTHOR_PROFILE = "eval_readonly_author"
ORACLE_PROFILE_LAYER = "aimwright-hidden-oracle-permissions"
ORACLE_PROFILE = "eval_oracle"
CANDIDATE_PROFILE = "eval_candidate"
PROFILE_SCHEMA_VERSION = 1
EFFECTIVE_CONFIG_MARKER = "# software-agent-evaluation-permissions-v1"
ORACLE_EFFECTIVE_CONFIG_MARKER = "# aimwright-hidden-oracle-permissions-v1"
UNSAFE_SYSTEM_TEMP_ROOTS = tuple(
    {Path(path).resolve() for path in ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp")}
)


class PermissionProfileError(RuntimeError):
    """Raised when a scored-run permission profile cannot be bound exactly."""


@dataclass(frozen=True)
class PermissionProfileBinding:
    config_path: Path
    config_sha256: str
    base_config_sha256: str
    profile_fragment_sha256: str
    manifest: dict[str, Any]
    base_config_bytes: bytes
    profile_fragment_bytes: bytes


def validate_model_temp_root(root: Path) -> Path:
    resolved = root.resolve()
    for unsafe in UNSAFE_SYSTEM_TEMP_ROOTS:
        try:
            resolved.relative_to(unsafe)
        except ValueError:
            continue
        raise PermissionProfileError(
            "model temp root must stay outside broad system temp roots whose "
            f"platform permission is writable: {resolved}"
        )
    resolved.mkdir(parents=True, exist_ok=True)
    if not resolved.is_dir():
        raise PermissionProfileError(f"model temp root is unavailable: {resolved}")
    return resolved


def validate_sensitive_paths(paths: Iterable[Path]) -> None:
    for path in paths:
        resolved = path.resolve()
        for unsafe in UNSAFE_SYSTEM_TEMP_ROOTS:
            try:
                resolved.relative_to(unsafe)
            except ValueError:
                continue
            raise PermissionProfileError(
                "evaluator, source, auth, or artifact paths must stay outside broad "
                f"system temp roots: {resolved}"
            )


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def profile_for_turn(mode: str, *, workspace_writes: str) -> str:
    if mode == "plan" or workspace_writes == "forbidden":
        return PLAN_PROFILE
    if mode == "default" and workspace_writes in {"allowed", "allowed-after-default"}:
        return DEFAULT_PROFILE
    raise PermissionProfileError(
        f"invalid mode/authority combination: mode={mode!r}, "
        f"workspace_writes={workspace_writes!r}"
    )


def build_profile_manifest(
    *,
    workspace: Path,
    plugin_roots: Iterable[Path],
    denied_roots: Iterable[Path],
    default_workspace_access: str,
) -> dict[str, Any]:
    if default_workspace_access not in {"read", "write"}:
        raise PermissionProfileError("default workspace access must be read or write")
    resolved_workspace = workspace.resolve()
    if not resolved_workspace.is_dir():
        raise PermissionProfileError(f"workspace is unavailable: {resolved_workspace}")
    resolved_plugins = sorted(
        {root.resolve() for root in plugin_roots}, key=lambda path: path.as_posix()
    )
    resolved_denied = sorted(
        {root.resolve() for root in denied_roots}, key=lambda path: path.as_posix()
    )
    for root in resolved_plugins:
        if not root.is_dir():
            raise PermissionProfileError(f"plugin root is unavailable: {root}")
        if root == resolved_workspace:
            raise PermissionProfileError("plugin root must differ from the scored workspace")
        if root.is_relative_to(resolved_workspace) or resolved_workspace.is_relative_to(root):
            raise PermissionProfileError(
                "workspace and plugin roots must not contain one another"
            )
    for root in resolved_denied:
        if root == resolved_workspace or root in resolved_plugins:
            raise PermissionProfileError("an allowed root cannot also be explicitly denied")
        if root.is_relative_to(resolved_workspace):
            raise PermissionProfileError("a denied root cannot be nested in the workspace")
        if resolved_workspace.is_relative_to(root):
            raise PermissionProfileError(
                "a denied root cannot be an ancestor of the workspace"
            )
        if any(root.is_relative_to(plugin) for plugin in resolved_plugins):
            raise PermissionProfileError("a denied root cannot be nested in a plugin root")
        if any(plugin.is_relative_to(root) for plugin in resolved_plugins):
            raise PermissionProfileError(
                "a denied root cannot be an ancestor of a plugin root"
            )

    def entries(workspace_access: str) -> list[dict[str, str]]:
        values = [
            {"path": ":root", "access": "deny"},
            {"path": ":minimal", "access": "read"},
        ]
        values.extend({"path": str(root), "access": "deny"} for root in resolved_denied)
        values.append({"path": str(resolved_workspace), "access": workspace_access})
        values.extend({"path": str(root), "access": "read"} for root in resolved_plugins)
        return values

    return {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "config_layer": PROFILE_LAYER,
        "default_profile": PLAN_PROFILE,
        "workspace": str(resolved_workspace),
        "plugin_roots": [str(root) for root in resolved_plugins],
        "denied_roots": [str(root) for root in resolved_denied],
        "profiles": {
            PLAN_PROFILE: {
                "filesystem": entries("read"),
                "network_enabled": False,
            },
            DEFAULT_PROFILE: {
                "filesystem": entries(default_workspace_access),
                "network_enabled": False,
            },
        },
    }


def render_profile_config(manifest: dict[str, Any]) -> bytes:
    validate_profile_manifest(manifest)
    profiles = manifest["profiles"]

    lines = [f"default_permissions = {_toml_string(PLAN_PROFILE)}", ""]
    for profile_name in (PLAN_PROFILE, DEFAULT_PROFILE):
        profile = profiles[profile_name]
        if not isinstance(profile, dict) or profile.get("network_enabled") is not False:
            raise PermissionProfileError(f"{profile_name} must disable network access")
        filesystem = profile.get("filesystem")
        if not isinstance(filesystem, list) or not filesystem:
            raise PermissionProfileError(f"{profile_name} filesystem entries are missing")
        lines.extend(
            [
                f"[permissions.{profile_name}]",
                f'description = "Isolated software-agent {profile_name} permissions"',
                "",
                f"[permissions.{profile_name}.filesystem]",
            ]
        )
        for entry in filesystem:
            if not isinstance(entry, dict) or set(entry) != {"path", "access"}:
                raise PermissionProfileError(f"{profile_name} filesystem entry is malformed")
            path = entry["path"]
            access = entry["access"]
            if not isinstance(path, str) or access not in {"deny", "read", "write"}:
                raise PermissionProfileError(f"{profile_name} filesystem entry is invalid")
            lines.append(f"{_toml_string(path)} = {_toml_string(access)}")
        lines.extend(
            [
                "",
                f"[permissions.{profile_name}.network]",
                "enabled = false",
                "",
            ]
        )
    return ("\n".join(lines).rstrip() + "\n").encode("utf-8")


def remap_profile_manifest(
    manifest: dict[str, Any], remap: Callable[[str], str]
) -> dict[str, Any]:
    """Rebuild a manifest after a path-only evidence projection.

    Literal replacement can change lexical order.  Rebuilding prevents a safe
    projection from producing a manifest whose root arrays and filesystem
    entries disagree solely because their aliases sort differently.
    """

    validate_profile_manifest(manifest)
    workspace = remap(manifest["workspace"])
    plugins = sorted({remap(value) for value in manifest["plugin_roots"]})
    denied = sorted({remap(value) for value in manifest["denied_roots"]})
    default_entries = manifest["profiles"][DEFAULT_PROFILE]["filesystem"]
    default_access = next(
        entry["access"]
        for entry in default_entries
        if entry["path"] == manifest["workspace"]
    )

    def entries(workspace_access: str) -> list[dict[str, str]]:
        return [
            {"path": ":root", "access": "deny"},
            {"path": ":minimal", "access": "read"},
            *({"path": value, "access": "deny"} for value in denied),
            {"path": workspace, "access": workspace_access},
            *({"path": value, "access": "read"} for value in plugins),
        ]

    projected = {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "config_layer": PROFILE_LAYER,
        "default_profile": PLAN_PROFILE,
        "workspace": workspace,
        "plugin_roots": plugins,
        "denied_roots": denied,
        "profiles": {
            PLAN_PROFILE: {"filesystem": entries("read"), "network_enabled": False},
            DEFAULT_PROFILE: {
                "filesystem": entries(default_access),
                "network_enabled": False,
            },
        },
    }
    validate_profile_manifest(projected)
    return projected


def compose_effective_config(base_config: bytes, profile_fragment: bytes) -> bytes:
    try:
        base_text = base_config.decode("utf-8")
        base_value = tomllib.loads(base_text) if base_text.strip() else {}
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise PermissionProfileError(f"isolated base config is not valid UTF-8 TOML: {exc}") from exc
    forbidden = {"default_permissions", "permissions", "profile", "profiles"}
    conflicts = sorted(forbidden & set(base_value))
    if conflicts:
        raise PermissionProfileError(
            "isolated base config already defines permission/profile fields: "
            + ", ".join(conflicts)
        )
    fragment_text = profile_fragment.decode("utf-8")
    first_line, separator, permission_tables = fragment_text.partition("\n\n")
    if not separator or not first_line.startswith("default_permissions = "):
        raise PermissionProfileError("permission profile fragment root scalar drifted")
    base_body = base_text.rstrip()
    sections = [first_line]
    if base_body:
        sections.append(base_body)
    sections.extend([EFFECTIVE_CONFIG_MARKER, permission_tables.rstrip()])
    effective = ("\n\n".join(sections) + "\n").encode("utf-8")
    try:
        parsed = tomllib.loads(effective.decode("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise PermissionProfileError(f"effective permission config is invalid TOML: {exc}") from exc
    if parsed.get("default_permissions") != PLAN_PROFILE:
        raise PermissionProfileError("effective config default_permissions drifted")
    profiles = parsed.get("permissions")
    if not isinstance(profiles, dict) or set(profiles) != {PLAN_PROFILE, DEFAULT_PROFILE}:
        raise PermissionProfileError("effective config named permission profiles drifted")
    return effective


def validate_profile_manifest(manifest: dict[str, Any]) -> None:
    expected_top = {
        "schema_version",
        "config_layer",
        "default_profile",
        "workspace",
        "plugin_roots",
        "denied_roots",
        "profiles",
    }
    if not isinstance(manifest, dict) or set(manifest) != expected_top:
        raise PermissionProfileError("permission profile manifest keys drifted")
    if manifest.get("schema_version") != PROFILE_SCHEMA_VERSION:
        raise PermissionProfileError("permission profile manifest schema drifted")
    if manifest.get("config_layer") != PROFILE_LAYER:
        raise PermissionProfileError("permission profile config layer drifted")
    if manifest.get("default_profile") != PLAN_PROFILE:
        raise PermissionProfileError("permission profile default must be eval_plan")

    workspace_raw = manifest.get("workspace")
    plugin_raw = manifest.get("plugin_roots")
    denied_raw = manifest.get("denied_roots")
    if not isinstance(workspace_raw, str) or not Path(workspace_raw).is_absolute():
        raise PermissionProfileError("permission profile workspace must be absolute")
    for label, values in (("plugin_roots", plugin_raw), ("denied_roots", denied_raw)):
        if (
            not isinstance(values, list)
            or not all(isinstance(value, str) and Path(value).is_absolute() for value in values)
            or len(values) != len(set(values))
            or values != sorted(values)
        ):
            raise PermissionProfileError(f"permission profile {label} must be sorted unique absolute paths")
    assert isinstance(plugin_raw, list) and isinstance(denied_raw, list)
    workspace = Path(workspace_raw)
    plugins = [Path(value) for value in plugin_raw]
    denied = [Path(value) for value in denied_raw]
    if any(
        plugin == workspace
        or plugin.is_relative_to(workspace)
        or workspace.is_relative_to(plugin)
        for plugin in plugins
    ):
        raise PermissionProfileError("workspace and plugin roots overlap")
    for root in denied:
        if (
            root == workspace
            or root.is_relative_to(workspace)
            or workspace.is_relative_to(root)
        ):
            raise PermissionProfileError("denied root overlaps the workspace")
        if any(
            root == plugin
            or root.is_relative_to(plugin)
            or plugin.is_relative_to(root)
            for plugin in plugins
        ):
            raise PermissionProfileError("denied root overlaps a plugin root")

    profiles = manifest.get("profiles")
    if not isinstance(profiles, dict) or set(profiles) != {PLAN_PROFILE, DEFAULT_PROFILE}:
        raise PermissionProfileError("permission profile set drifted")
    for profile_name in (PLAN_PROFILE, DEFAULT_PROFILE):
        profile = profiles[profile_name]
        if not isinstance(profile, dict) or set(profile) != {"filesystem", "network_enabled"}:
            raise PermissionProfileError(f"{profile_name} keys drifted")
        if profile.get("network_enabled") is not False:
            raise PermissionProfileError(f"{profile_name} must disable network access")
        filesystem = profile.get("filesystem")
        workspace_access = "read"
        if profile_name == DEFAULT_PROFILE:
            if not isinstance(filesystem, list):
                raise PermissionProfileError("eval_default filesystem is missing")
            workspace_entries = [
                entry
                for entry in filesystem
                if isinstance(entry, dict) and entry.get("path") == workspace_raw
            ]
            if len(workspace_entries) != 1 or workspace_entries[0].get("access") not in {
                "read",
                "write",
            }:
                raise PermissionProfileError("eval_default workspace access is invalid")
            workspace_access = workspace_entries[0]["access"]
        expected = [
            {"path": ":root", "access": "deny"},
            {"path": ":minimal", "access": "read"},
            *({"path": value, "access": "deny"} for value in denied_raw),
            {"path": workspace_raw, "access": workspace_access},
            *({"path": value, "access": "read"} for value in plugin_raw),
        ]
        if filesystem != expected:
            raise PermissionProfileError(f"{profile_name} filesystem entries drifted")


def install_profile_config(
    *,
    codex_home: Path,
    workspace: Path,
    plugin_roots: Iterable[Path],
    denied_roots: Iterable[Path],
    default_workspace_access: str,
    config_name: str | None = None,
) -> PermissionProfileBinding:
    manifest = build_profile_manifest(
        workspace=workspace,
        plugin_roots=plugin_roots,
        denied_roots=denied_roots,
        default_workspace_access=default_workspace_access,
    )
    rendered = render_profile_config(manifest)
    selected_name = config_name or f"{PROFILE_LAYER}.config.toml"
    if selected_name not in {"config.toml", f"{PROFILE_LAYER}.config.toml"}:
        raise PermissionProfileError("permission profile config filename is invalid")
    config_path = codex_home.resolve() / selected_name
    if selected_name == "config.toml":
        base_config = config_path.read_bytes() if config_path.exists() else b""
        effective = compose_effective_config(base_config, rendered)
    else:
        if config_path.exists():
            raise PermissionProfileError(f"permission profile config already exists: {config_path}")
        base_config = b""
        effective = rendered
    config_path.write_bytes(effective)
    config_path.chmod(0o600)
    digest = _sha256_bytes(effective)
    if _sha256_bytes(config_path.read_bytes()) != digest:
        raise PermissionProfileError("permission profile config changed after creation")
    return PermissionProfileBinding(
        config_path,
        digest,
        _sha256_bytes(base_config),
        _sha256_bytes(rendered),
        manifest,
        base_config,
        rendered,
    )


def verify_profile_binding(binding: PermissionProfileBinding) -> None:
    rendered = render_profile_config(binding.manifest)
    if _sha256_bytes(rendered) != binding.profile_fragment_sha256:
        raise PermissionProfileError("permission profile semantic/fragment hash mismatch")
    if _sha256_bytes(binding.base_config_bytes) != binding.base_config_sha256:
        raise PermissionProfileError("permission base config hash mismatch")
    if binding.profile_fragment_bytes != rendered:
        raise PermissionProfileError("permission profile fragment bytes drifted")
    expected_effective = compose_effective_config(
        binding.base_config_bytes, binding.profile_fragment_bytes
    )
    if _sha256_bytes(expected_effective) != binding.config_sha256:
        raise PermissionProfileError("permission effective config hash mismatch")
    if not binding.config_path.is_file():
        raise PermissionProfileError("permission profile config is unavailable")
    if binding.config_path.read_bytes() != expected_effective:
        raise PermissionProfileError("permission profile config bytes drifted")


def build_author_profile_manifest(*, workspace: Path) -> dict[str, Any]:
    resolved = workspace.resolve()
    if not resolved.is_dir():
        raise PermissionProfileError(f"workspace is unavailable: {resolved}")
    return {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "config_layer": AUTHOR_PROFILE_LAYER,
        "default_profile": AUTHOR_PROFILE,
        "workspace": str(resolved),
        "plugin_roots": [],
        "denied_roots": [],
        "profiles": {
            AUTHOR_PROFILE: {
                "filesystem": [
                    {"path": ":root", "access": "deny"},
                    {"path": ":minimal", "access": "read"},
                    {"path": str(resolved), "access": "read"},
                ],
                "network_enabled": False,
            }
        },
    }


def render_author_profile_config(manifest: dict[str, Any]) -> bytes:
    workspace_raw = manifest.get("workspace")
    if not isinstance(workspace_raw, str) or not Path(workspace_raw).is_absolute():
        raise PermissionProfileError("author permission workspace is malformed")
    expected = {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "config_layer": AUTHOR_PROFILE_LAYER,
        "default_profile": AUTHOR_PROFILE,
        "workspace": workspace_raw,
        "plugin_roots": [],
        "denied_roots": [],
        "profiles": {
            AUTHOR_PROFILE: {
                "filesystem": [
                    {"path": ":root", "access": "deny"},
                    {"path": ":minimal", "access": "read"},
                    {"path": workspace_raw, "access": "read"},
                ],
                "network_enabled": False,
            }
        },
    }
    if manifest != expected:
        raise PermissionProfileError("author permission manifest drifted")
    lines = [
        f"default_permissions = {_toml_string(AUTHOR_PROFILE)}",
        "",
        f"[permissions.{AUTHOR_PROFILE}]",
        'description = "Isolated read-only author permissions"',
        "",
        f"[permissions.{AUTHOR_PROFILE}.filesystem]",
    ]
    for entry in manifest["profiles"][AUTHOR_PROFILE]["filesystem"]:
        lines.append(
            f"{_toml_string(entry['path'])} = {_toml_string(entry['access'])}"
        )
    lines.extend(
        [
            "",
            f"[permissions.{AUTHOR_PROFILE}.network]",
            "enabled = false",
            "",
        ]
    )
    return "\n".join(lines).encode("utf-8")


def install_author_profile_config(
    *, codex_home: Path, workspace: Path
) -> PermissionProfileBinding:
    manifest = build_author_profile_manifest(workspace=workspace)
    rendered = render_author_profile_config(manifest)
    config_path = codex_home.resolve() / "config.toml"
    if config_path.exists():
        raise PermissionProfileError(
            f"author permission config already exists: {config_path}"
        )
    config_path.write_bytes(rendered)
    config_path.chmod(0o600)
    digest = _sha256_bytes(rendered)
    return PermissionProfileBinding(
        config_path=config_path,
        config_sha256=digest,
        base_config_sha256=_sha256_bytes(b""),
        profile_fragment_sha256=digest,
        manifest=manifest,
        base_config_bytes=b"",
        profile_fragment_bytes=rendered,
    )


def verify_author_profile_binding(binding: PermissionProfileBinding) -> None:
    rendered = render_author_profile_config(binding.manifest)
    if (
        binding.base_config_bytes != b""
        or binding.base_config_sha256 != _sha256_bytes(b"")
        or binding.profile_fragment_bytes != rendered
        or binding.profile_fragment_sha256 != _sha256_bytes(rendered)
        or binding.config_sha256 != _sha256_bytes(rendered)
        or not binding.config_path.is_file()
        or binding.config_path.read_bytes() != rendered
    ):
        raise PermissionProfileError("author permission profile binding drifted")


def _oracle_entries(
    *,
    workspace: str,
    sealed_oracle_root: str,
    denied_roots: list[str],
    profile_name: str,
) -> list[dict[str, str]]:
    if profile_name == ORACLE_PROFILE:
        workspace_access = "deny"
        sealed_access = "read"
    elif profile_name == CANDIDATE_PROFILE:
        workspace_access = "read"
        sealed_access = "deny"
    else:
        raise PermissionProfileError(
            f"unknown hidden-oracle permission profile {profile_name!r}"
        )
    return [
        {"path": ":root", "access": "deny"},
        {"path": ":minimal", "access": "read"},
        *({"path": value, "access": "deny"} for value in denied_roots),
        {"path": workspace, "access": workspace_access},
        {"path": sealed_oracle_root, "access": sealed_access},
    ]


def build_oracle_profile_manifest(
    *,
    workspace: Path,
    sealed_oracle_root: Path,
    denied_roots: Iterable[Path],
) -> dict[str, Any]:
    """Build mutually exclusive trusted-oracle and candidate-code profiles.

    No sandboxed command receives both capabilities: ``eval_oracle`` can read
    the sealed verifier but not the candidate tree, while ``eval_candidate``
    can read and execute candidate code but cannot read the sealed verifier.
    """

    resolved_workspace = workspace.resolve()
    resolved_sealed = sealed_oracle_root.resolve()
    if not resolved_workspace.is_dir():
        raise PermissionProfileError(
            f"oracle candidate workspace is unavailable: {resolved_workspace}"
        )
    if not resolved_sealed.is_dir():
        raise PermissionProfileError(
            f"sealed oracle root is unavailable: {resolved_sealed}"
        )
    if (
        resolved_workspace == resolved_sealed
        or resolved_workspace.is_relative_to(resolved_sealed)
        or resolved_sealed.is_relative_to(resolved_workspace)
    ):
        raise PermissionProfileError(
            "candidate workspace and sealed oracle root must not overlap"
        )
    resolved_denied = sorted(
        {root.resolve() for root in denied_roots}, key=lambda path: path.as_posix()
    )
    for root in resolved_denied:
        if (
            root == resolved_workspace
            or root.is_relative_to(resolved_workspace)
            or resolved_workspace.is_relative_to(root)
        ):
            raise PermissionProfileError(
                "a denied root cannot overlap the candidate workspace"
            )
        if (
            root == resolved_sealed
            or root.is_relative_to(resolved_sealed)
            or resolved_sealed.is_relative_to(root)
        ):
            raise PermissionProfileError(
                "a denied root cannot overlap the sealed oracle root"
            )
    workspace_value = str(resolved_workspace)
    sealed_value = str(resolved_sealed)
    denied_values = [str(root) for root in resolved_denied]
    manifest = {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "config_layer": ORACLE_PROFILE_LAYER,
        "default_profile": ORACLE_PROFILE,
        "workspace": workspace_value,
        "sealed_oracle_root": sealed_value,
        "denied_roots": denied_values,
        "profiles": {
            ORACLE_PROFILE: {
                "filesystem": _oracle_entries(
                    workspace=workspace_value,
                    sealed_oracle_root=sealed_value,
                    denied_roots=denied_values,
                    profile_name=ORACLE_PROFILE,
                ),
                "network_enabled": False,
            },
            CANDIDATE_PROFILE: {
                "filesystem": _oracle_entries(
                    workspace=workspace_value,
                    sealed_oracle_root=sealed_value,
                    denied_roots=denied_values,
                    profile_name=CANDIDATE_PROFILE,
                ),
                "network_enabled": False,
            },
        },
    }
    validate_oracle_profile_manifest(manifest)
    return manifest


def validate_oracle_profile_manifest(manifest: dict[str, Any]) -> None:
    expected_top = {
        "schema_version",
        "config_layer",
        "default_profile",
        "workspace",
        "sealed_oracle_root",
        "denied_roots",
        "profiles",
    }
    if not isinstance(manifest, dict) or set(manifest) != expected_top:
        raise PermissionProfileError("hidden-oracle profile manifest keys drifted")
    if manifest.get("schema_version") != PROFILE_SCHEMA_VERSION:
        raise PermissionProfileError("hidden-oracle profile schema drifted")
    if manifest.get("config_layer") != ORACLE_PROFILE_LAYER:
        raise PermissionProfileError("hidden-oracle profile layer drifted")
    if manifest.get("default_profile") != ORACLE_PROFILE:
        raise PermissionProfileError(
            "hidden-oracle default profile must be eval_oracle"
        )
    workspace = manifest.get("workspace")
    sealed = manifest.get("sealed_oracle_root")
    denied = manifest.get("denied_roots")
    if (
        not isinstance(workspace, str)
        or not Path(workspace).is_absolute()
        or not isinstance(sealed, str)
        or not Path(sealed).is_absolute()
    ):
        raise PermissionProfileError(
            "hidden-oracle allowed roots must be absolute paths"
        )
    if (
        not isinstance(denied, list)
        or not all(
            isinstance(value, str) and Path(value).is_absolute()
            for value in denied
        )
        or denied != sorted(set(denied))
    ):
        raise PermissionProfileError(
            "hidden-oracle denied roots must be sorted unique absolute paths"
        )
    workspace_path = Path(workspace)
    sealed_path = Path(sealed)
    if (
        workspace_path == sealed_path
        or workspace_path.is_relative_to(sealed_path)
        or sealed_path.is_relative_to(workspace_path)
    ):
        raise PermissionProfileError(
            "hidden-oracle workspace and sealed roots overlap"
        )
    for value in denied:
        denied_path = Path(value)
        if any(
            denied_path == allowed
            or denied_path.is_relative_to(allowed)
            or allowed.is_relative_to(denied_path)
            for allowed in (workspace_path, sealed_path)
        ):
            raise PermissionProfileError(
                "hidden-oracle denied root overlaps an allowed root"
            )
    profiles = manifest.get("profiles")
    if not isinstance(profiles, dict) or set(profiles) != {
        ORACLE_PROFILE,
        CANDIDATE_PROFILE,
    }:
        raise PermissionProfileError("hidden-oracle profile set drifted")
    for profile_name in (ORACLE_PROFILE, CANDIDATE_PROFILE):
        profile = profiles[profile_name]
        if (
            not isinstance(profile, dict)
            or set(profile) != {"filesystem", "network_enabled"}
            or profile.get("network_enabled") is not False
        ):
            raise PermissionProfileError(
                f"hidden-oracle profile {profile_name} keys drifted"
            )
        expected = _oracle_entries(
            workspace=workspace,
            sealed_oracle_root=sealed,
            denied_roots=denied,
            profile_name=profile_name,
        )
        if profile.get("filesystem") != expected:
            raise PermissionProfileError(
                f"hidden-oracle profile {profile_name} filesystem drifted"
            )


def render_oracle_profile_config(manifest: dict[str, Any]) -> bytes:
    validate_oracle_profile_manifest(manifest)
    lines = [f"default_permissions = {_toml_string(ORACLE_PROFILE)}", ""]
    for profile_name in (ORACLE_PROFILE, CANDIDATE_PROFILE):
        profile = manifest["profiles"][profile_name]
        lines.extend(
            [
                f"[permissions.{profile_name}]",
                f'description = "Aimwright hidden oracle {profile_name} isolation"',
                "",
                f"[permissions.{profile_name}.filesystem]",
            ]
        )
        for entry in profile["filesystem"]:
            lines.append(
                f"{_toml_string(entry['path'])} = "
                f"{_toml_string(entry['access'])}"
            )
        lines.extend(
            [
                "",
                f"[permissions.{profile_name}.network]",
                "enabled = false",
                "",
            ]
        )
    return ("\n".join(lines).rstrip() + "\n").encode("utf-8")


def remap_oracle_profile_manifest(
    manifest: dict[str, Any], remap: Callable[[str], str]
) -> dict[str, Any]:
    validate_oracle_profile_manifest(manifest)
    workspace = remap(manifest["workspace"])
    sealed = remap(manifest["sealed_oracle_root"])
    denied = sorted({remap(value) for value in manifest["denied_roots"]})
    projected = {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "config_layer": ORACLE_PROFILE_LAYER,
        "default_profile": ORACLE_PROFILE,
        "workspace": workspace,
        "sealed_oracle_root": sealed,
        "denied_roots": denied,
        "profiles": {
            profile_name: {
                "filesystem": _oracle_entries(
                    workspace=workspace,
                    sealed_oracle_root=sealed,
                    denied_roots=denied,
                    profile_name=profile_name,
                ),
                "network_enabled": False,
            }
            for profile_name in (ORACLE_PROFILE, CANDIDATE_PROFILE)
        },
    }
    validate_oracle_profile_manifest(projected)
    return projected


def compose_oracle_effective_config(
    base_config: bytes, profile_fragment: bytes
) -> bytes:
    try:
        base_text = base_config.decode("utf-8")
        base_value = tomllib.loads(base_text) if base_text.strip() else {}
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise PermissionProfileError(
            f"hidden-oracle base config is not valid UTF-8 TOML: {exc}"
        ) from exc
    forbidden = {"default_permissions", "permissions", "profile", "profiles"}
    conflicts = sorted(forbidden & set(base_value))
    if conflicts:
        raise PermissionProfileError(
            "hidden-oracle base config defines permission/profile fields: "
            + ", ".join(conflicts)
        )
    fragment_text = profile_fragment.decode("utf-8")
    first_line, separator, permission_tables = fragment_text.partition("\n\n")
    if (
        not separator
        or first_line
        != f"default_permissions = {_toml_string(ORACLE_PROFILE)}"
    ):
        raise PermissionProfileError(
            "hidden-oracle profile fragment root scalar drifted"
        )
    sections = [first_line]
    if base_text.rstrip():
        sections.append(base_text.rstrip())
    sections.extend(
        [ORACLE_EFFECTIVE_CONFIG_MARKER, permission_tables.rstrip()]
    )
    effective = ("\n\n".join(sections) + "\n").encode("utf-8")
    try:
        parsed = tomllib.loads(effective.decode("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise PermissionProfileError(
            f"hidden-oracle effective config is invalid TOML: {exc}"
        ) from exc
    if parsed.get("default_permissions") != ORACLE_PROFILE:
        raise PermissionProfileError(
            "hidden-oracle effective default profile drifted"
        )
    profiles = parsed.get("permissions")
    if not isinstance(profiles, dict) or set(profiles) != {
        ORACLE_PROFILE,
        CANDIDATE_PROFILE,
    }:
        raise PermissionProfileError(
            "hidden-oracle effective named profiles drifted"
        )
    return effective


def install_oracle_profile_config(
    *,
    codex_home: Path,
    workspace: Path,
    sealed_oracle_root: Path,
    denied_roots: Iterable[Path],
    config_name: str = "config.toml",
) -> PermissionProfileBinding:
    if config_name != "config.toml":
        raise PermissionProfileError(
            "hidden-oracle permission config filename must be config.toml"
        )
    manifest = build_oracle_profile_manifest(
        workspace=workspace,
        sealed_oracle_root=sealed_oracle_root,
        denied_roots=denied_roots,
    )
    fragment = render_oracle_profile_config(manifest)
    config_path = codex_home.resolve() / config_name
    base = config_path.read_bytes() if config_path.exists() else b""
    effective = compose_oracle_effective_config(base, fragment)
    config_path.write_bytes(effective)
    config_path.chmod(0o600)
    binding = PermissionProfileBinding(
        config_path=config_path,
        config_sha256=_sha256_bytes(effective),
        base_config_sha256=_sha256_bytes(base),
        profile_fragment_sha256=_sha256_bytes(fragment),
        manifest=manifest,
        base_config_bytes=base,
        profile_fragment_bytes=fragment,
    )
    verify_oracle_profile_binding(binding)
    return binding


def verify_oracle_profile_binding(binding: PermissionProfileBinding) -> None:
    validate_oracle_profile_manifest(binding.manifest)
    fragment = render_oracle_profile_config(binding.manifest)
    if (
        binding.profile_fragment_bytes != fragment
        or _sha256_bytes(fragment) != binding.profile_fragment_sha256
        or _sha256_bytes(binding.base_config_bytes)
        != binding.base_config_sha256
    ):
        raise PermissionProfileError(
            "hidden-oracle profile semantic/fragment hash mismatch"
        )
    effective = compose_oracle_effective_config(
        binding.base_config_bytes, binding.profile_fragment_bytes
    )
    if (
        _sha256_bytes(effective) != binding.config_sha256
        or not binding.config_path.is_file()
        or binding.config_path.read_bytes() != effective
    ):
        raise PermissionProfileError(
            "hidden-oracle effective config binding drifted"
        )
