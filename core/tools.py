"""Tool execution and command helpers.

The agent's file and command tools live here: path resolution, one-time
approval tokens, redaction-aware output capture and the shell runner. It logs
and redacts through core.log and core.redaction directly.
"""

import contextvars
import json
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from core.agents_md import save_agents_md
from core.boolean import parse_bool
from core.config import (
    APPROVAL_TTL_SECONDS,
    AUTH_FILE,
    COMMAND_MAX_OUTPUT_BYTES,
    COMMAND_TIMEOUT_SECONDS,
    ENV_FILE,
    HISTORY_ROOT,
    MAX_PENDING_APPROVALS,
    PROJECT_ROOT,
    PROJECT_ROOT_TEXT,
    PROTECTED_NAMES,
    PROTECTED_PARTS,
    SENSITIVE_ENV_PARTS,
    SETTINGS_FILE,
    SETTINGS_KEY_FILE,
    TOOL_ALIASES,
    TOOL_MAX_READ_BYTES,
    TOOL_MAX_WRITE_BYTES,
    WORKSPACE_ROOT,
)
from core.log import log_event
from core.mcp.config import enabled_mcp_servers
from core.mcp.manager import mcp_manager
from core.mcp.protocol import McpError
from core.memory import DATABASE_FILE, DREAMS_FILE, MEMORY_DIR, MEMORY_FILE
from core.paths import normalized_path_under
from core.provider_catalog import PROVIDERS
from core.redaction import (
    PEM_LOOKBACK_BYTES,
    mask_unterminated_pem,
    pem_state,
    redact_command_output,
    redact_secrets,
)
from core.connectors import connector_environment, record_command_result
from core.schedule_store import (
    SCHEDULE_LOCK,
    load_schedules,
    save_schedules,
    validate_cron,
)
from core.settings import (
    SETTINGS_LOCK,
    load_settings,
    normalize_custom_key_name,
    normalize_machine_access_allowlist,
    normalize_tool_timeout,
    secret_values,
    stored_custom_api_keys,
)
from core.settings_update import (
    SettingsUpdateError,
    apply_agent_settings,
    settings_snapshot,
)
from core.skills import read_skill, save_skill, skill_path


PENDING_TOOL_REQUESTS: dict[str, dict[str, Any]] = {}
PENDING_APPROVAL_LOCK = threading.Lock()
# Absolute monotonic deadline for the tool call running in this context. Only
# run_command consumes it: it owns a child process group that can actually be
# killed. Other tools are short local reads and writes, so they run directly on
# the caller's thread with no wrapper and no abandoned worker.
TOOL_DEADLINE: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "tool_deadline", default=None
)
# Cooperative cancellation for the current tool call. The chat route sets it to
# the turn's cancel check, and run_command polls it so Stop kills a running
# command instead of waiting for the deadline.
TOOL_CANCEL: contextvars.ContextVar[Callable[[], bool] | None] = contextvars.ContextVar(
    "tool_cancel", default=None
)
# A scheduled job may use only the Settings keys it declared. None means the
# caller did not restrict the environment (an interactive chat turn).
COMMAND_KEY_ALLOWLIST: contextvars.ContextVar[frozenset[str] | None] = (
    contextvars.ContextVar("command_key_allowlist", default=None)
)
# An unattended run (a scheduled job) turns MCP tools off for its context, so
# no external server credential is used without a person present.
MCP_TOOLS_ALLOWED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "mcp_tools_allowed", default=True
)


def tool_cancel_requested() -> bool:
    """Whether the running tool call was asked to stop."""
    check = TOOL_CANCEL.get()
    if check is None:
        return False
    try:
        return bool(check())
    except Exception:
        return False


@dataclass
class ToolSpec:
    """Declaration of one agent tool.

    ``handler`` receives (arguments, approved) and returns a result dict.
    ``approval_required`` means the user must approve before the handler runs.
    """

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any], bool], dict[str, Any]]
    approval_required: bool = False


class ToolRegistry:
    """Registry of agent tools with native function-calling schemas."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        """Register one tool spec. Replaces any existing spec with the same name."""
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        """Return the spec for *name*, or None if not registered."""
        return self._tools.get(name)

    def all(self) -> list[ToolSpec]:
        """Return all registered tool specs in registration order."""
        return list(self._tools.values())

    def definitions(self) -> list[dict[str, Any]]:
        """Return OpenAI-compatible tool definitions for all registered tools."""
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            }
            for spec in self._tools.values()
        ]

    def approval_required_names(self) -> set[str]:
        """Return the names of tools that require user approval before execution."""
        return {spec.name for spec in self._tools.values() if spec.approval_required}


# The single registry used by run_local_tool() and tool_definitions().
TOOL_REGISTRY = ToolRegistry()


def resolve_project_path(raw_path: str, must_exist: bool = False) -> Path:
    """Resolve a user path inside the project while blocking protected files."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("A path inside the project is required")
    project_root = PROJECT_ROOT.resolve()
    candidate = normalized_path_under(
        raw_path, project_root, "Only paths inside the project folder are allowed"
    )
    # Repeat the normalized prefix check here: CodeQL only treats a startswith()
    # guard in this function as a barrier for the accesses below.
    candidate_text = os.path.normpath(str(candidate))
    if candidate_text == PROJECT_ROOT_TEXT:
        candidate_text = PROJECT_ROOT_TEXT + os.sep
    if not candidate_text.startswith(PROJECT_ROOT_TEXT + os.sep):
        raise ValueError("Only paths inside the project folder are allowed")
    candidate = Path(candidate_text)
    relative_text = os.path.relpath(str(candidate), str(project_root))
    relative_parts: list[str] = (
        [] if relative_text == os.curdir else relative_text.split(os.sep)
    )
    if (
        any(part in PROTECTED_PARTS for part in relative_parts)
        or candidate.name in PROTECTED_NAMES
    ):
        raise ValueError("Access to files or folders holding secrets is not allowed")
    resolved_candidate = candidate.resolve()
    for target in configured_secret_targets():
        if resolved_candidate == target or target in resolved_candidate.parents:
            raise ValueError(
                "Access to files or folders holding secrets is not allowed"
            )
    if must_exist and not candidate.exists():
        raise FileNotFoundError(f"Path not found: {raw_path}")
    return candidate


def machine_access_enabled(settings: dict[str, Any] | None = None) -> bool:
    """Return whether tools may reach the whole machine instead of the project only."""
    settings = settings if settings is not None else load_settings()
    return bool(settings.get("machine_access", True))


def machine_access_roots(settings: dict[str, Any] | None = None) -> list[Path]:
    """Return canonical roots permitted to machine-scoped file tools."""
    settings = settings if settings is not None else load_settings()
    workspace = WORKSPACE_ROOT
    if not workspace.is_absolute():
        workspace = PROJECT_ROOT / workspace
    roots = [PROJECT_ROOT.resolve(), workspace.resolve()]
    roots.extend(
        Path(path).resolve()
        for path in normalize_machine_access_allowlist(
            settings.get("machine_access_allowlist")
        )
    )
    return list(dict.fromkeys(roots))


def machine_path_allowed(path: Path, settings: dict[str, Any] | None = None) -> bool:
    """Check a canonical path against the machine access allowlist."""
    candidate = Path(os.path.realpath(os.path.abspath(str(path))))
    return any(
        root == candidate or root in candidate.parents
        for root in machine_access_roots(settings)
    )


def approval_required_tools(settings: dict[str, Any] | None = None) -> set[str]:
    """Return the tools that need a fresh, single-use user approval.

    Derived from :data:`TOOL_REGISTRY`: when machine access is on, every
    tool except read-only listing and settings reading needs approval;
    otherwise only the tools flagged ``approval_required`` do. Per-tool
    policies from settings override the base decision: ``"always"``
    requires approval even in auto mode, ``"never"`` skips approval even
    in manual mode, and ``"default"`` (or missing) follows command_mode.
    """
    settings = settings if settings is not None else load_settings()
    if machine_access_enabled(settings):
        required = {
            spec.name
            for spec in TOOL_REGISTRY.all()
            if spec.name not in {"get_settings", "ask_user"}
        }
    else:
        required = set(TOOL_REGISTRY.approval_required_names())
    policies = settings.get("tool_approval_policies", {}) or {}
    for tool_name, policy in policies.items():
        if policy == "always":
            required.add(tool_name)
        elif policy == "never":
            required.discard(tool_name)
    # MCP tools are external and start approval-gated, even in auto mode.
    if enabled_mcp_servers(settings):
        try:
            required.update(mcp_manager.tool_names(settings))
        except Exception as exc:  # noqa: BLE001 - keep the local tool list usable
            log_event(
                "mcp.discovery_failed",
                "Could not list MCP tools",
                error=str(exc)[:200],
            )
    return required


def resolve_tool_path(raw_path: str, must_exist: bool = False) -> Path:
    """Resolve a tool path safely for tool execution requests."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("A path is required")
    candidate = normalized_path_under(
        raw_path,
        PROJECT_ROOT,
        "The path is outside the project folder and is not allowed",
        PermissionError,
    )
    candidate_text = os.path.normpath(str(candidate))
    if candidate_text == PROJECT_ROOT_TEXT:
        candidate_text = PROJECT_ROOT_TEXT + os.sep
    if not candidate_text.startswith(PROJECT_ROOT_TEXT + os.sep):
        raise PermissionError(
            "The path is outside the project folder and is not allowed"
        )
    candidate = Path(candidate_text)
    if must_exist and not candidate.exists():
        raise FileNotFoundError(f"Path not found: {raw_path}")
    return candidate


def resolve_machine_path(raw_path: str, must_exist: bool = False) -> Path:
    """Resolve a path anywhere on the machine for machine-access tools.

    Machine access is the documented default; without this resolver the tools
    advertised as machine-scoped still refused every path outside the project.
    The parent is resolved through realpath before ".." is collapsed, so a
    symlinked folder cannot turn an approved write into a different file, and
    the final component may still be missing because write_file creates it.
    protected_write_target() resolves the finished path before it decides, so a
    symlinked final file is checked against the same secret rules.
    """
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("A path is required")
    raw_text = raw_path.strip()
    if "\x00" in raw_text:
        raise ValueError("Invalid path")
    expanded = os.path.expanduser(raw_text)
    parent_text, name = os.path.split(expanded)
    if not name or name in {".", ".."}:
        raise ValueError("Invalid path")
    if os.sep in name or (os.altsep and os.altsep in name):
        raise ValueError("Invalid path")
    resolved_parent = os.path.realpath(parent_text or os.curdir)
    candidate = Path(os.path.normpath(os.path.join(resolved_parent, name)))
    if must_exist and not candidate.exists():
        raise FileNotFoundError(f"Path not found: {raw_path}")
    return candidate


def workspace_directory() -> Path:
    """Return the agent working folder."""
    root = Path(os.path.normpath(str(PROJECT_ROOT / WORKSPACE_ROOT)))
    root.mkdir(parents=True, exist_ok=True)
    return root


def workspace_tool_path(raw_path: Any) -> Path:
    """Resolve a tool path against the agent working folder, not the app folder.

    A relative path (or no path at all) belongs to the agent working folder,
    while an absolute path or one starting with ~ still reaches the rest of
    the machine when machine access is on.
    """
    text = "" if raw_path is None else str(raw_path).strip()
    if not text or text in {".", "./"}:
        return workspace_directory()
    expanded = os.path.expanduser(text)
    if os.path.isabs(expanded):
        return Path(os.path.normpath(expanded))
    return Path(os.path.normpath(os.path.join(str(workspace_directory()), expanded)))


def configured_secret_targets() -> list[Path]:
    """Return the settings, auth, history, memory and certificate paths in use."""
    # ENV_FILE is included because .env itself can be a symlink: resolving the
    # write target would otherwise hide the protected name behind its target.
    targets = [SETTINGS_FILE, SETTINGS_KEY_FILE, AUTH_FILE, HISTORY_ROOT, ENV_FILE]
    # The memory paths can be moved with AI_WEB_MEMORY_*; the static names above
    # would then miss them, so the configured locations are compared too.
    targets.extend(
        [
            MEMORY_FILE,
            DREAMS_FILE,
            DATABASE_FILE,
            Path(f"{DATABASE_FILE}-wal"),
            Path(f"{DATABASE_FILE}-shm"),
            MEMORY_DIR,
        ]
    )
    for name in ("AI_WEB_TLS_CERT", "AI_WEB_TLS_KEY"):
        value = os.getenv(name, "").strip()
        if value:
            targets.append(Path(value))
    resolved: list[Path] = []
    for target in targets:
        try:
            resolved.append(target.expanduser().resolve())
        except OSError:
            continue
    return resolved


def protected_write_target(path: Path) -> bool:
    """Return True when a write would touch a secret or machine-specific file.

    These files hold API keys, pairing state, certificates and conversation
    history, so no tool may overwrite them even when machine access is on.
    The settings, auth, history and certificate locations can be moved with
    environment variables, so the configured paths are compared as well: a
    write to a custom settings file must stay blocked like the default one.
    The final path is fully canonicalized with realpath so a symlink that
    points at a protected file is caught, and existing files are compared by
    inode so a hard link to a protected file is also caught.
    """
    parts = [part for part in path.parts if part not in {"/", "", "."}]
    if any(part in PROTECTED_NAMES for part in parts):
        return True
    if any(part in PROTECTED_PARTS for part in parts):
        return True
    try:
        expanded = os.path.expanduser(str(path))
        resolved = os.path.realpath(expanded)
    except OSError:
        return False
    resolved_path = Path(resolved)
    resolved_parts = [
        part for part in resolved_path.parts if part not in {"/", "", "."}
    ]
    if any(
        part in PROTECTED_NAMES or part in PROTECTED_PARTS for part in resolved_parts
    ):
        return True
    for target in configured_secret_targets():
        if resolved_path == target or target in resolved_path.parents:
            return True
    # Hard links share an inode with their target even though path text
    # differs. Only compare when the file already exists.
    try:
        src_stat = os.stat(expanded)
    except OSError:
        return False
    for target in configured_secret_targets():
        try:
            tgt_stat = os.stat(target)
        except OSError:
            continue
        if src_stat.st_ino == tgt_stat.st_ino and src_stat.st_dev == tgt_stat.st_dev:
            return True
    return False


def display_tool_path(path: Path) -> str:
    """Show a path the file tools can resolve back to the same location.

    Relative paths passed to read_file, write_file and list_files are resolved
    inside the workspace folder, so workspace files must be displayed relative
    to that folder. A project-relative path such as ``workspace/scripts/x.py``
    would make the model pass it back and open ``workspace/workspace/scripts``.
    Files outside the workspace stay absolute because that is how relative
    paths resolve there too.
    """
    workspace = WORKSPACE_ROOT
    if not workspace.is_absolute():
        workspace = PROJECT_ROOT / workspace
    try:
        return str(path.resolve().relative_to(workspace.resolve()))
    except ValueError:
        return str(path)


def ensure_safe_command_token(token: str) -> None:
    """Reject command arguments that point outside the project or at protected files."""
    normalized = token.replace("\\", "/").strip()
    if not normalized or normalized.startswith("-"):
        return
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    if normalized.startswith(("/", "~")) or ".." in parts:
        raise ValueError("The command must reference paths inside the project only")
    if any(part in PROTECTED_PARTS or part in PROTECTED_NAMES for part in parts):
        raise ValueError("Access to files or folders holding secrets is not allowed")
    # The lexical checks above miss a symlink inside the project that points
    # outside it (or into a protected folder): resolve the token the way the
    # commands run it (from the project root) and check the real target.
    resolved = os.path.normpath(
        os.path.realpath(os.path.join(PROJECT_ROOT_TEXT, normalized))
    )
    if resolved != PROJECT_ROOT_TEXT and not resolved.startswith(
        PROJECT_ROOT_TEXT + os.sep
    ):
        raise ValueError("The command must reference paths inside the project only")
    relative_parts = [
        part
        for part in os.path.relpath(resolved, PROJECT_ROOT_TEXT).split(os.sep)
        if part not in {"", "."}
    ]
    if any(part in PROTECTED_PARTS for part in relative_parts) or (
        relative_parts and relative_parts[-1] in PROTECTED_NAMES
    ):
        raise ValueError("Access to files or folders holding secrets is not allowed")


SAFE_GIT_SUBCOMMANDS = {"status", "diff", "log"}
SAFE_GIT_OPTIONS = {
    "-p",
    "-n",
    "--oneline",
    "--stat",
    "--shortstat",
    "--name-only",
    "--name-status",
    "--no-color",
    "--no-pager",
    "--graph",
    "--decorate",
    "--all",
    "--cached",
}
SAFE_LS_OPTIONS = {
    "-a",
    "-l",
    "-la",
    "-al",
    "-lh",
    "-lah",
    "-R",
    "-t",
    "-r",
    "-1",
    "-h",
}


# OpenAI-compatible tool definitions for native function calling. Each entry
# Tool handlers extracted from run_local_tool() so each tool can be
# registered in TOOL_REGISTRY and dispatched by name instead of a long
# if/elif chain. Every handler receives (arguments, approved) and returns
# a result dict.


def _handle_create_skill(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    if not approved:
        raise PermissionError("Creating a skill needs approval first")
    created = save_skill(
        str(arguments.get("name", "")),
        description=arguments.get("description", ""),
        content=arguments.get("content", ""),
        files=arguments.get("files"),
    )
    path = skill_path(created["name"])
    try:
        display_path = str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        display_path = str(path)
    result = tool_ok(
        "create_skill",
        name=created["name"],
        path=display_path,
        description=created["description"],
        files=created["files"],
    )
    log_event(
        "tool.success",
        f"Created skill {created['name']}",
        tool="create_skill",
        path=result["path"],
    )
    return result


def _handle_update_agents_md(
    arguments: dict[str, Any], approved: bool
) -> dict[str, Any]:
    if not approved:
        raise PermissionError("Updating AGENTS.md needs approval first")
    saved = save_agents_md(arguments.get("content"))
    result = tool_ok(
        "update_agents_md",
        path=saved["path"],
        bytes=saved["bytes"],
    )
    log_event(
        "tool.success",
        "Updated host AGENTS.md",
        tool="update_agents_md",
        path=result["path"],
        bytes=result["bytes"],
    )
    return result


def normalize_key_names(raw: Any) -> list[str]:
    """Parse and validate key_names input: split strings, trim items, drop invalid."""
    if isinstance(raw, str):
        key_names = [item.strip() for item in raw.split(",") if item.strip()]
    elif isinstance(raw, list):
        key_names = [str(item).strip() for item in raw if str(item).strip()]
    else:
        key_names = []
    validated_key_names: list[str] = []
    for name in key_names:
        try:
            validated_key_names.append(normalize_custom_key_name(name))
        except ValueError:
            continue
    return validated_key_names


def _handle_create_schedule(
    arguments: dict[str, Any], approved: bool
) -> dict[str, Any]:
    if not approved:
        raise PermissionError("Creating a scheduled job needs approval first")
    job_name = str(arguments.get("name", "")).strip()
    prompt = str(arguments.get("prompt", "")).strip()
    if not job_name or not prompt:
        raise ValueError("A job name and prompt are required")
    schedule = validate_cron(arguments.get("schedule", ""))
    provider = str(arguments.get("provider", "")).strip().lower()
    if provider and provider not in PROVIDERS:
        raise ValueError("Unknown provider")
    model = str(arguments.get("model", "")).strip()[:200]
    if provider and not model:
        raise ValueError("A model is required when the job selects a provider")
    discord_channel_id = str(arguments.get("discord_channel_id", "")).strip()[:30]
    if discord_channel_id and not discord_channel_id.isdigit():
        raise ValueError("The Discord Channel ID must be a number")
    key_names = normalize_key_names(arguments.get("key_names"))
    job = {
        "id": str(uuid.uuid4()),
        "name": job_name[:100],
        "schedule": schedule,
        "prompt": prompt[:10_000],
        "provider": provider,
        "model": model,
        "discord_channel_id": discord_channel_id,
        "key_names": key_names,
        "enabled": parse_bool(arguments.get("enabled", True), False),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "last_run_at": None,
        "last_status": None,
        "last_error": "",
    }
    with SCHEDULE_LOCK:
        jobs = load_schedules()
        jobs.append(job)
        save_schedules(jobs)
    log_event(
        "schedule.created",
        f"Created scheduled job {job['name']}",
        job=job["id"],
        schedule=schedule,
    )
    return tool_ok(
        "create_schedule",
        job=job,
        timezone=datetime.now().astimezone().tzname(),
    )


def _handle_list_schedules(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    items = [
        {
            "id": job.get("id", ""),
            "name": job.get("name", ""),
            "schedule": job.get("schedule", ""),
            "prompt": job.get("prompt", ""),
            "provider": job.get("provider", ""),
            "model": job.get("model", ""),
            "discord_channel_id": job.get("discord_channel_id", ""),
            "key_names": job.get("key_names", []),
            "enabled": bool(job.get("enabled", True)),
            "last_status": job.get("last_status", ""),
            "last_run_at": job.get("last_run_at"),
        }
        for job in load_schedules()
        if isinstance(job, dict)
    ]
    result = tool_ok(
        "list_schedules",
        jobs=items,
        count=len(items),
        timezone=datetime.now().astimezone().tzname(),
    )
    log_event(
        "tool.success", "Used list_schedules", tool="list_schedules", count=len(items)
    )
    return result


def _handle_get_settings(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    snapshot = settings_snapshot()
    log_event("tool.success", "Used get_settings", tool="get_settings")
    return tool_ok("get_settings", settings=snapshot)


def _handle_update_settings(
    arguments: dict[str, Any], approved: bool
) -> dict[str, Any]:
    if not approved:
        raise PermissionError("Changing settings needs approval first")
    nested = arguments.get("settings")
    body = (
        nested
        if isinstance(nested, dict)
        else {key: value for key, value in arguments.items() if key != "settings"}
    )
    if not body:
        raise ValueError(
            'A settings object is required, for example {"settings":{"agent_name":"Mux"}}'
        )
    try:
        updated, changed = apply_agent_settings(body)
    except SettingsUpdateError as exc:
        raise ValueError(str(exc)) from exc
    if changed:
        log_event(
            "settings.updated",
            "Updated settings with a tool call",
            keys=",".join(changed),
        )
    return tool_ok(
        "update_settings",
        updated=changed,
        settings=settings_snapshot(updated),
    )


def _handle_update_schedule(
    arguments: dict[str, Any], approved: bool
) -> dict[str, Any]:
    if not approved:
        raise PermissionError("Editing a scheduled job needs approval first")
    job_id = str(arguments.get("job_id", "")).strip()
    if not job_id:
        raise ValueError("job_id is required")
    with SCHEDULE_LOCK:
        jobs = load_schedules()
        job = next((item for item in jobs if item.get("id") == job_id), None)
        if not job:
            raise ValueError(
                "Scheduled job not found (call list_schedules to read the real job ids)"
            )
        if "schedule" in arguments:
            job["schedule"] = validate_cron(arguments["schedule"])
        if "name" in arguments:
            job["name"] = str(arguments["name"]).strip()[:100] or job.get("name", "")
        if "prompt" in arguments:
            job["prompt"] = str(arguments["prompt"]).strip()[:10_000]
        if "provider" in arguments or "model" in arguments:
            provider = (
                str(arguments.get("provider", job.get("provider", ""))).strip().lower()
            )
            if provider and provider not in PROVIDERS:
                raise ValueError("Unknown provider")
            if provider != job.get("provider") and "model" not in arguments:
                # The old model belongs to the old provider.
                model = ""
            else:
                model = str(arguments.get("model", job.get("model", ""))).strip()[:200]
            if provider and not model:
                raise ValueError("A model is required when the job selects a provider")
            job["provider"] = provider
            job["model"] = model
        if "discord_channel_id" in arguments:
            channel_id = str(arguments["discord_channel_id"]).strip()[:30]
            if channel_id and not channel_id.isdigit():
                raise ValueError("The Discord Channel ID must be a number")
            job["discord_channel_id"] = channel_id
        if "key_names" in arguments:
            job["key_names"] = normalize_key_names(arguments["key_names"])
        if "enabled" in arguments:
            job["enabled"] = parse_bool(arguments["enabled"], job.get("enabled", True))
        save_schedules(jobs)
    log_event("schedule.updated", f"Updated scheduled job {job['name']}", job=job_id)
    return tool_ok(
        "update_schedule",
        job=job,
        timezone=datetime.now().astimezone().tzname(),
    )


def _handle_list_files(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    machine_access = machine_access_enabled()
    requested_path = str(workspace_tool_path(arguments.get("path", ".")))
    if machine_access:
        root = resolve_machine_path(requested_path, must_exist=True)
        if not machine_path_allowed(root):
            raise PermissionError("The path is outside the machine access allowlist")
        if protected_write_target(root):
            raise PermissionError(
                "Access to files or folders holding secrets is not allowed"
            )
    else:
        # Check the project boundary and protected names before requiring the
        # target to exist. Protected runtime folders may be absent in a fresh
        # checkout, but must still be rejected as protected paths.
        root = resolve_tool_path(requested_path)
        root_text = os.path.normpath(str(root))
        if root_text == PROJECT_ROOT_TEXT:
            root_text = PROJECT_ROOT_TEXT + os.sep
        if not root_text.startswith(PROJECT_ROOT_TEXT + os.sep):
            raise PermissionError(
                "The path is outside the project folder and is not allowed"
            )
        root = Path(root_text)
        # The root itself may be a protected folder (.git, history, certs):
        # filtering only the children would still list it when it is passed
        # directly, so reject a protected root the way read_file does.
        relative_parts = [
            part
            for part in os.path.relpath(root_text, PROJECT_ROOT_TEXT).split(os.sep)
            if part not in {"", "."}
        ]
        if any(part in PROTECTED_PARTS for part in relative_parts) or (
            relative_parts and relative_parts[-1] in PROTECTED_NAMES
        ):
            raise PermissionError(
                "Access to files or folders holding secrets is not allowed"
            )
    if not root.exists():
        raise FileNotFoundError(f"Path not found: {requested_path}")
    if not root.is_dir():
        raise ValueError("This path is not a folder")
    files: list[str] = []
    truncated = False
    for dirpath, dirnames, filenames in os.walk(root):
        if not machine_access:
            dirnames[:] = sorted(
                directory for directory in dirnames if directory not in PROTECTED_PARTS
            )
        for filename in sorted(filenames):
            if not machine_access and filename in PROTECTED_NAMES:
                continue
            if len(files) >= 500:
                truncated = True
                break
            files.append(display_tool_path(Path(dirpath, filename)))
        if truncated:
            break
    result = tool_ok(
        "list_files",
        files=files,
        truncated=truncated,
        scope="machine" if machine_access else "project",
    )
    log_event("tool.success", "Used list_files", tool="list_files", count=len(files))
    return result


def _handle_read_file(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    machine_access = machine_access_enabled()
    if not str(arguments.get("path") or "").strip():
        raise ValueError(
            "A file path is required (relative paths resolve inside the workspace folder)"
        )
    requested_path = str(workspace_tool_path(arguments.get("path", "")))
    if machine_access:
        path = resolve_machine_path(requested_path, must_exist=True)
        if not machine_path_allowed(path):
            raise PermissionError("The path is outside the machine access allowlist")
    else:
        path = resolve_project_path(requested_path, must_exist=True)
        file_text = os.path.normpath(str(path))
        if not file_text.startswith(PROJECT_ROOT_TEXT + os.sep):
            raise PermissionError(
                "The path is outside the project folder and is not allowed"
            )
        path = Path(file_text)
    if not path.is_file():
        raise ValueError("This path is not a file")
    if machine_access and protected_write_target(path):
        raise PermissionError(
            "Reading files that hold secrets, certificates or history is not allowed"
        )
    if path.stat().st_size > TOOL_MAX_READ_BYTES:
        raise ValueError("The file is larger than the allowed read size")
    if machine_access:
        with SETTINGS_LOCK:
            try:
                secrets_before_read = secret_values()
            except (OSError, ValueError):
                secrets_before_read = []
            content = path.read_text(encoding="utf-8", errors="replace")
            content = redact_secrets(content)
            content = redact_command_output(content, secrets_before_read)
    else:
        content = path.read_text(encoding="utf-8", errors="replace")
    result = tool_ok(
        "read_file",
        path=display_tool_path(path),
        content=content,
        scope="machine" if machine_access else "project",
    )
    log_event("tool.success", "Used read_file", tool="read_file", path=result["path"])
    return result


def _handle_write_file(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    if not approved:
        raise PermissionError("Writing a file needs approval first")
    machine_access = machine_access_enabled()
    if not str(arguments.get("path") or "").strip():
        raise ValueError(
            "A file path is required (relative paths resolve inside the workspace folder)"
        )
    requested_path = str(workspace_tool_path(arguments.get("path", "")))
    if machine_access:
        path = resolve_machine_path(requested_path)
        if not machine_path_allowed(path):
            raise PermissionError("The path is outside the machine access allowlist")
    else:
        path = resolve_tool_path(requested_path)
        write_text = os.path.normpath(str(path))
        if not write_text.startswith(PROJECT_ROOT_TEXT + os.sep):
            raise PermissionError(
                "The path is outside the project folder and is not allowed"
            )
        path = Path(write_text)
    content = arguments.get("content", "")
    if (
        not isinstance(content, str)
        or len(content.encode("utf-8")) > TOOL_MAX_WRITE_BYTES
    ):
        raise ValueError("The file content is larger than allowed")
    if protected_write_target(path):
        raise PermissionError(
            "Writing files that hold secrets, certificates or history is not allowed"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    result = tool_ok(
        "write_file",
        path=display_tool_path(path),
        bytes=len(content.encode("utf-8")),
    )
    log_event(
        "tool.success",
        "Used write_file",
        tool="write_file",
        path=result["path"],
        bytes=result["bytes"],
    )
    return result


def _handle_run_command(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    if not approved:
        raise PermissionError("Running a command needs approval first")
    command = arguments.get("command", "")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("A command is required")
    command = command.strip()
    if len(command) > 4000:
        raise ValueError("The command is too long (4000 characters max)")
    if machine_access_enabled():
        (
            returncode,
            stdout,
            stderr,
            timed_out,
            truncated,
            duration_ms,
            launch_secrets,
        ) = run_shell_process(command, workspace_directory())
        if timed_out:
            returncode = 124
        secrets_found = secret_values(launch_secrets)
        ok = returncode == 0 and not timed_out
        result: dict[str, Any] = {
            "tool": "run_command",
            "ok": ok,
            "command": redact_command_output(command, secrets_found),
            "returncode": returncode,
            "stdout": redact_command_output(stdout, secrets_found),
            "stderr": redact_command_output(stderr, secrets_found),
            "timed_out": timed_out,
            "truncated": truncated,
            "duration_ms": duration_ms,
            "scope": "machine",
        }
        if not ok:
            result["error"] = f"Command exited with code {returncode}" + (
                " (timed out)" if timed_out else ""
            )
        # The connector page shows a red frame for a service whose command
        # failed, so the result goes to the connector layer before it leaves.
        record_command_result(command, ok)
        log_event(
            "tool.success" if ok else "tool.failed",
            f"Command finished ({returncode})",
            tool="run_command",
            command=redact_command_output(command, secrets_found)[:300],
            duration_ms=duration_ms,
        )
        return result
    argv = parse_command(command)
    secrets_found = secret_values()
    timed_out = False
    try:
        completed = subprocess.run(
            argv,
            cwd=PROJECT_ROOT,
            shell=False,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
        returncode = completed.returncode
        stdout, stderr = completed.stdout, completed.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = 124
        stdout, stderr = captured_text(exc.stdout), captured_text(exc.stderr)
    stdout, stdout_cut = tail_text(stdout)
    stderr, stderr_cut = tail_text(stderr)
    ok = returncode == 0 and not timed_out
    result: dict[str, Any] = {
        "tool": "run_command",
        "ok": ok,
        "command": redact_command_output(command, secrets_found),
        "returncode": returncode,
        "stdout": redact_command_output(stdout, secrets_found),
        "stderr": redact_command_output(stderr, secrets_found),
        "timed_out": timed_out,
        "truncated": stdout_cut or stderr_cut,
        "scope": "project",
    }
    if not ok:
        result["error"] = f"Command exited with code {returncode}" + (
            " (timed out)" if timed_out else ""
        )
    record_command_result(command, ok)
    log_event(
        "tool.success" if ok else "tool.failed",
        f"Command finished ({returncode})",
        tool="run_command",
        command=redact_command_output(command, secrets_found)[:300],
    )
    return result


def _handle_use_skill(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    """Load one skill's SKILL.md so the model can follow it step by step.

    The catalog in the system prompt only carries names and descriptions; this
    tool is the progressive-disclosure step that loads the full instructions,
    and calling it again with another skill chains skills in a workflow without
    sending every SKILL.md on every turn.
    """
    name = str(arguments.get("name") or "").strip()
    if not name:
        raise ValueError("A skill name is required")
    info = read_skill(name)
    result = tool_ok(
        "use_skill",
        name=info["name"],
        description=info["description"],
        content=info["content"],
        files=info["files"],
        scope="skills",
    )
    log_event("tool.success", "Loaded a skill", tool="use_skill", skill=info["name"])
    return result


def _handle_ask_user(arguments: dict[str, Any], approved: bool) -> dict[str, Any]:
    # ask_user is intercepted by the chat route before reaching run_local_tool.
    # It never executes server-side; this handler exists only for the registry.
    return tool_ok("ask_user", arguments=arguments)


# Register every tool with its JSON schema and handler. Schemas mirror the
# arguments each handler accepts, so native function calling and the legacy
# text-based protocol share one source of truth.
TOOL_REGISTRY.register(
    ToolSpec(
        name="read_file",
        description="อ่านเนื้อหาของไฟล์ข้อความ เส้นทางสัมพัทธ์จะถูกแก้ไขภายในโฟลเดอร์ทำงาน",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "เส้นทางไฟล์ที่ต้องการอ่าน"},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        handler=_handle_read_file,
        approval_required=False,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="write_file",
        description="เขียนข้อความลงไฟล์ เส้นทางสัมพัทธ์จะถูกแก้ไขภายในโฟลเดอร์ทำงาน ต้องได้รับการอนุมัติจากผู้ใช้ก่อนทุกครั้ง",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "เส้นทางไฟล์ที่ต้องการเขียน"},
                "content": {"type": "string", "description": "เนื้อหาที่จะเขียนลงไป"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        handler=_handle_write_file,
        approval_required=True,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="run_command",
        description="รันคำสั่ง shell บนเครื่อง ต้องได้รับการอนุมัติจากผู้ใช้ก่อนทุกครั้ง",
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "คำสั่ง shell ที่ต้องการรัน"},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
        handler=_handle_run_command,
        approval_required=True,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="list_files",
        description="แสดงรายการไฟล์ในโฟลเดอร์ เส้นทางสัมพัทธ์จะถูกแก้ไขภายในโฟลเดอร์ทำงาน",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "เส้นทางโฟลเดอร์ (ค่าเริ่มต้นคือโฟลเดอร์ปัจจุบัน)",
                },
            },
            "additionalProperties": False,
        },
        handler=_handle_list_files,
        approval_required=False,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="create_skill",
        description="สร้างหรือปรับปรุง skill (โฟลเดอร์ที่มี SKILL.md และไฟล์เสริม) ต้องได้รับการอนุมัติจากผู้ใช้ก่อนทุกครั้ง",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "ชื่อ skill"},
                "description": {
                    "type": "string",
                    "description": "อธิบายว่า skill ทำอะไรและควรใช้เมื่อไร",
                },
                "content": {"type": "string", "description": "เนื้อหา SKILL.md"},
                "files": {
                    "type": "object",
                    "description": "ไฟล์เพิ่มเติม เช่น {'scripts/fetch.py': '...'}",
                    "additionalProperties": {"type": "string"},
                },
            },
            "required": ["name", "description", "content"],
            "additionalProperties": False,
        },
        handler=_handle_create_skill,
        approval_required=True,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="update_agents_md",
        description=(
            "สร้างหรือเขียนทับไฟล์ AGENTS.md ในโฟลเดอร์ workspace/ บน host ด้วยเนื้อหาใหม่ทั้งหมด "
            "ใช้เมื่อผู้ใช้ขอให้เพิ่ม แก้ไข หรือลบคำสั่งประจำ host "
            "ต้องได้รับการอนุมัติจากผู้ใช้ก่อนทุกครั้ง"
        ),
        parameters={
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "เนื้อหาใหม่ทั้งหมดของ AGENTS.md",
                },
            },
            "required": ["content"],
            "additionalProperties": False,
        },
        handler=_handle_update_agents_md,
        approval_required=True,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="create_schedule",
        description="สร้างงานกำหนดการ (cron job) ให้รันเป็นระยะ ต้องได้รับการอนุมัติจากผู้ใช้ก่อนทุกครั้ง",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "ชื่องาน"},
                "schedule": {"type": "string", "description": "ตาราง cron 5 ฟิลด์"},
                "prompt": {"type": "string", "description": "คำสั่งที่ให้รัน"},
                "provider": {
                    "type": "string",
                    "description": "ผู้ให้บริการของงาน (ตัวเลือก)",
                },
                "model": {
                    "type": "string",
                    "description": "โมเดลที่ใช้ (บังคับเมื่อเลือก provider)",
                },
                "discord_channel_id": {
                    "type": "string",
                    "description": "ไอดีห้อง Discord (ตัวเลือก)",
                },
                "key_names": {
                    "type": "string",
                    "description": "ชื่อคีย์ API ที่งานนี้ต้องการ คั่นด้วยเครื่องหมายจุลภาค เช่น WEATHER_API_KEY,NEWS_API_KEY (ตัวเลือก)",
                },
                "enabled": {"type": "boolean", "description": "เปิดใช้งานหรือไม่ (ตัวเลือก)"},
            },
            "required": ["name", "schedule", "prompt"],
            "additionalProperties": False,
        },
        handler=_handle_create_schedule,
        approval_required=True,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="list_schedules",
        description="แสดงรายการงานกำหนดการทั้งหมด",
        parameters={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=_handle_list_schedules,
        approval_required=False,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="update_schedule",
        description="แก้ไขงานกำหนดการที่มีอยู่แล้ว ต้องระบุ job_id ต้องได้รับการอนุมัติจากผู้ใช้ก่อนทุกครั้ง",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "ไอดีของงานที่ต้องการแก้ไข"},
                "schedule": {
                    "type": "string",
                    "description": "ตาราง cron ใหม่ (ตัวเลือก)",
                },
                "name": {"type": "string", "description": "ชื่อใหม่ (ตัวเลือก)"},
                "prompt": {"type": "string", "description": "คำสั่งใหม่ (ตัวเลือก)"},
                "provider": {
                    "type": "string",
                    "description": "ผู้ให้บริการใหม่ (ตัวเลือก)",
                },
                "model": {
                    "type": "string",
                    "description": "โมเดลใหม่ (บังคับเมื่อเลือก provider)",
                },
                "discord_channel_id": {
                    "type": "string",
                    "description": "ไอดีห้อง Discord ใหม่ (ตัวเลือก)",
                },
                "key_names": {
                    "type": "string",
                    "description": "ชื่อคีย์ API ที่งานนี้ต้องการ คั่นด้วยเครื่องหมายจุลภาค เช่น WEATHER_API_KEY,NEWS_API_KEY (ตัวเลือก)",
                },
                "enabled": {"type": "boolean", "description": "เปิดใช้งานหรือไม่ (ตัวเลือก)"},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
        handler=_handle_update_schedule,
        approval_required=True,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="get_settings",
        description="อ่านค่าการตั้งค่าปัจจุบันของระบบ",
        parameters={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=_handle_get_settings,
        approval_required=False,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="update_settings",
        description="เปลี่ยนค่าการตั้งค่าระบบ ต้องได้รับการอนุมัติจากผู้ใช้ก่อนทุกครั้ง",
        parameters={
            "type": "object",
            "properties": {
                "settings": {
                    "type": "object",
                    "description": "ออบเจกต์ค่าตั้งค่าที่ต้องการเปลี่ยน",
                },
            },
            "additionalProperties": False,
        },
        handler=_handle_update_settings,
        approval_required=True,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="use_skill",
        description=(
            "Load a skill's full SKILL.md before following it. Call it again with the "
            "next skill when a task needs several skills in order."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Skill name from the catalog",
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        handler=_handle_use_skill,
        approval_required=False,
    )
)
TOOL_REGISTRY.register(
    ToolSpec(
        name="ask_user",
        description="ถามผู้ใช้และให้เลือกจากตัวเลือก 2-8 ข้อ ใช้เมื่อไม่แน่ใจในการตัดสินใจที่ผู้ใช้เท่านั้นที่ทำได้",
        parameters={
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "คำถามที่จะถามผู้ใช้"},
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 2,
                    "maxItems": 8,
                    "description": "ตัวเลือกคำตอบ 2-8 ข้อ",
                },
            },
            "required": ["question", "options"],
            "additionalProperties": False,
        },
        handler=_handle_ask_user,
        approval_required=False,
    )
)


def tool_definitions(
    settings: dict[str, Any] | None = None, *, include_mcp: bool = True
) -> list[dict[str, Any]]:
    """Return OpenAI-compatible tool definitions for native function calling.

    MCP tools are included only for interactive turns; scheduled jobs and the
    Discord bot pass ``include_mcp=False`` so an unattended run never uses an
    external server's credentials.
    """
    definitions = TOOL_REGISTRY.definitions()
    if include_mcp:
        try:
            active = settings if settings is not None else load_settings()
            definitions.extend(mcp_manager.tool_definitions(active))
        except Exception as exc:  # noqa: BLE001 - local tools must stay available
            log_event(
                "mcp.discovery_failed",
                "Could not list MCP tools",
                error=str(exc)[:200],
            )
    return definitions


def tool_ok(tool: str, **data: Any) -> dict[str, Any]:
    """Build a standardized successful tool result.

    Every result carries ``tool`` and ``ok`` so the model can tell at a glance
    whether the call succeeded, plus any tool-specific ``data`` fields at the
    top level for backward compatibility. The first parameter is named
    ``tool`` so a tool's own ``name`` field does not collide with it.
    """
    result: dict[str, Any] = {"tool": tool, "ok": True}
    result.update(data)
    return result


def tool_error(name: str, error: str) -> dict[str, Any]:
    """Build a standardized failed tool result."""
    return {"tool": name, "ok": False, "error": error}


def parse_command(command: str) -> list[str]:
    """Parse one whitelisted command into argv without ever invoking a shell."""
    if any(
        character in command
        for character in ("\n", "\r", ";", "|", "&", ">", "<", "`", "$(")
    ):
        raise ValueError("The command uses syntax that is not allowed")
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        raise ValueError("Invalid command format") from exc
    if not argv:
        raise ValueError("A command is required")
    binary, rest = argv[0], argv[1:]
    if binary == "pwd":
        if rest:
            raise ValueError("pwd takes no arguments")
    elif binary == "ls":
        for token in rest:
            if token.startswith("-"):
                if token not in SAFE_LS_OPTIONS:
                    raise ValueError(f"ls option {token} is not allowed")
            else:
                ensure_safe_command_token(token)
    elif binary == "git":
        if not rest or rest[0] not in SAFE_GIT_SUBCOMMANDS:
            raise ValueError("Only git status, git diff and git log are allowed")
        for token in rest[1:]:
            if token.startswith("-"):
                if token not in SAFE_GIT_OPTIONS and not token.lstrip("-").isdigit():
                    raise ValueError(f"git option {token} is not allowed")
            else:
                ensure_safe_command_token(token)
        # .git/config and .gitattributes can point at external programs or
        # textconv filters; neither may run while inspecting the repository.
        argv = ["git", "-c", "diff.external=", "--no-pager", *rest]
        if rest[0] in {"diff", "log"}:
            argv.extend(["--no-ext-diff", "--no-textconv"])
    elif binary in {"python", "python3"}:
        if rest != ["-m", "py_compile", "app.py"]:
            raise ValueError("Only the app.py syntax check is allowed")
    else:
        raise ValueError("Only the defined project check commands are allowed")
    return argv


def request_tool_approval(name: str, arguments: dict[str, Any]) -> tuple[str, int]:
    """Create a short-lived approval token for a sensitive tool call.

    Returns the token and the unix timestamp it expires at. The expiry is
    derived from the same clock reading that is stored as ``created_at``, so
    the deadline the client shows matches what ``consume_tool_approval``
    accepts even when this call waits on the lock.
    """
    approval_id = secrets.token_urlsafe(24)
    now = time.time()
    with PENDING_APPROVAL_LOCK:
        for key, item in list(PENDING_TOOL_REQUESTS.items()):
            if now - item.get("created_at", 0) > APPROVAL_TTL_SECONDS:
                PENDING_TOOL_REQUESTS.pop(key, None)
        while len(PENDING_TOOL_REQUESTS) >= MAX_PENDING_APPROVALS:
            PENDING_TOOL_REQUESTS.pop(next(iter(PENDING_TOOL_REQUESTS)))
        PENDING_TOOL_REQUESTS[approval_id] = {
            "name": name,
            "arguments": arguments,
            "created_at": now,
        }
    return approval_id, int(now) + APPROVAL_TTL_SECONDS


def discard_tool_approvals(approval_ids: Any) -> int:
    """Drop pending approval tokens that belong to deleted or edited messages.

    A deleted conversation must not leave a usable approval behind in memory,
    even after its history file and banner are gone.
    """
    ids = (
        {
            approval_id
            for approval_id in approval_ids
            if isinstance(approval_id, str) and approval_id
        }
        if isinstance(approval_ids, (list, tuple, set))
        else set()
    )
    if not ids:
        return 0
    removed = 0
    with PENDING_APPROVAL_LOCK:
        for approval_id in ids:
            if PENDING_TOOL_REQUESTS.pop(approval_id, None) is not None:
                removed += 1
    return removed


def consume_tool_approval(
    approval_id: Any, name: str, arguments: dict[str, Any]
) -> bool:
    """Validate and consume a pending tool approval exactly once."""
    if not isinstance(approval_id, str) or not approval_id:
        return False
    now = time.time()
    with PENDING_APPROVAL_LOCK:
        # Validate before popping: an expired or mismatched attempt must not
        # destroy a token the page can still retry with the same values.
        pending = PENDING_TOOL_REQUESTS.get(approval_id)
        if not pending:
            return False
        if now - pending.get("created_at", 0) > APPROVAL_TTL_SECONDS:
            PENDING_TOOL_REQUESTS.pop(approval_id, None)
            return False
        if pending.get("name") != name or pending.get("arguments") != arguments:
            return False
        PENDING_TOOL_REQUESTS.pop(approval_id, None)
    return True


def run_local_tool(
    name: str,
    arguments: dict[str, Any],
    approved: bool = False,
    settings: dict[str, Any] | None = None,
    *,
    allow_mcp: bool = True,
) -> dict[str, Any]:
    """Execute one local tool call after checking approvals and arguments.

    Dispatches through :data:`TOOL_REGISTRY` instead of a long if/elif chain.
    Each registered tool spec carries its own handler and approval requirement.
    The effective approval requirement respects per-tool policies from settings:
    "always" requires approval, "never" skips approval, "default" follows the
    tool's static declaration.
    """
    requested_name = name
    name = TOOL_ALIASES.get(name, name)
    if name.startswith("mcp__"):
        if not allow_mcp or not MCP_TOOLS_ALLOWED.get():
            raise PermissionError(
                "MCP tools are not available in scheduled or automated runs"
            )
        if settings is None:
            settings = load_settings()
        policies = settings.get("tool_approval_policies", {}) or {}
        # MCP tools need approval by default even in auto mode; only an explicit
        # per-tool "never" policy lets one run without a fresh approval.
        if policies.get(name) != "never" and not approved:
            raise PermissionError(f"{name} needs approval first")
        log_event("tool.start", f"Starting {name}", tool=name, approved=approved)
        try:
            result = mcp_manager.call_tool(name, arguments, settings)
        except McpError as exc:
            log_event(
                "tool.failed",
                f"Tool {name} failed",
                tool=name,
                category=exc.category,
                error=exc.message[:300],
            )
            raise ValueError(exc.message) from exc
        except Exception as exc:
            log_event(
                "tool.failed", f"Tool {name} failed", tool=name, error=str(exc)[:300]
            )
            raise
        log_event(
            "tool.success",
            f"Used {name}",
            tool=name,
            ok=bool(result.get("ok", True)),
        )
        return result
    if requested_name != name:
        log_event(
            "tool.alias",
            f"Mapped tool name {requested_name} to {name}",
            requested=requested_name,
            tool=name,
        )
    spec = TOOL_REGISTRY.get(name)
    if spec is None:
        raise ValueError("Unknown tool")
    log_event("tool.start", f"Starting {name}", tool=name, approved=approved)
    # Determine effective approval requirement from settings policies.
    if settings is None:
        settings = load_settings()
    policies = settings.get("tool_approval_policies", {}) or {}
    policy = policies.get(name, "default")
    effective_approval_required = spec.approval_required
    if policy == "always":
        effective_approval_required = True
    elif policy == "never":
        effective_approval_required = False
    if effective_approval_required and not approved:
        raise PermissionError(f"{name} needs approval first")
    # When approval is not required (policy "never" or tool not marked), the
    # handler must see approved=True even if the caller passed approved=False.
    handler_approved = approved or not effective_approval_required
    # Only run_command has a killable deadline (its own process group); every
    # other tool runs directly so no worker thread is left behind after a
    # timeout, and no tool can still write after the turn moved on.
    timeout = tool_timeout_seconds(name, settings) if name == "run_command" else None
    token = TOOL_DEADLINE.set(time.monotonic() + timeout if timeout else None)
    try:
        result = spec.handler(arguments, handler_approved)
    except Exception as exc:
        log_event("tool.failed", f"Tool {name} failed", tool=name, error=str(exc)[:300])
        raise
    finally:
        TOOL_DEADLINE.reset(token)
    log_event("tool.success", f"Used {name}", tool=name, timeout_seconds=timeout)
    return result


def tool_timeout_seconds(name: str, settings: dict[str, Any]) -> int:
    """Return the deadline for one tool: its override first, then the default."""
    overrides = settings.get("agent_tool_timeouts")
    if isinstance(overrides, dict) and name in overrides:
        return normalize_tool_timeout(overrides[name])
    return normalize_tool_timeout(settings.get("agent_tool_timeout"))


def command_shell() -> str:
    """Pick an available POSIX shell, including Termux where /bin/sh may not exist."""
    for candidate in (
        os.getenv("SHELL"),
        shutil.which("bash"),
        shutil.which("sh"),
        "/system/bin/sh",
        "/bin/sh",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return "sh"


_COMMAND_ENV_OVERRIDES = {"PYTHONUNBUFFERED": "1"}


def command_custom_key_names(keys: dict[str, str] | None = None) -> list[str]:
    """Return the saved key names ``command_environment()`` actually exports.

    An inherited server variable with the same name wins over the saved key, so
    that name must not be offered to the model as a usable key. Names matching
    ``SENSITIVE_ENV_PARTS`` are dropped from the inherited environment first,
    which is why such keys stay injectable even when the server exports them.
    Values set by the runner after injection also take precedence.
    """
    inherited = {
        name
        for name in os.environ
        if not any(part in name.upper() for part in SENSITIVE_ENV_PARTS)
    }
    if keys is None:
        try:
            keys = stored_custom_api_keys(load_settings())
        except (OSError, ValueError):
            return []
    return sorted(
        name
        for name in keys
        if name not in inherited and name not in _COMMAND_ENV_OVERRIDES
    )


def command_environment() -> tuple[dict[str, str], list[str]]:
    """Inherit the server environment without exposing credentials to commands.

    Returns the child environment plus the custom key values injected into it,
    so a command's output can still be redacted when a key is deleted or
    replaced while that command is still running.
    """
    env = {
        name: value
        for name, value in os.environ.items()
        if not any(part in name.upper() for part in SENSITIVE_ENV_PARTS)
    }
    # Extra keys saved in Settings are exposed by name so a skill or command
    # can use e.g. "$WEATHER_API_KEY" without the value ever reaching the chat.
    # Connector tokens follow the same rule under their service env name.
    injected: list[str] = []
    allowlist = COMMAND_KEY_ALLOWLIST.get()
    try:
        settings = load_settings()
        extra = {
            **stored_custom_api_keys(settings),
            **connector_environment(settings),
        }
        for name, value in extra.items():
            if allowlist is not None and name not in allowlist:
                continue
            if name in env:
                continue
            env[name] = value
            injected.append(value)
    except (OSError, ValueError):
        pass
    env.setdefault("TERM", "xterm-256color")
    env.setdefault("LANG", "C.UTF-8")
    env.update(_COMMAND_ENV_OVERRIDES)
    return env, injected


def read_command_capture(handle: Any) -> tuple[str, bool]:
    """Read at most the tail of a captured stream so runaway output cannot exhaust memory."""
    handle.flush()
    handle.seek(0, os.SEEK_END)
    size = handle.tell()
    start = max(0, size - COMMAND_MAX_OUTPUT_BYTES)
    cut = start > 0
    # A private key block may open before the tail starts, so derive the
    # redaction state from a bounded window in front of it instead of relying on
    # the BEGIN line being inside the returned text.
    starts_inside = False
    if cut:
        lookback_start = max(0, start - PEM_LOOKBACK_BYTES)
        handle.seek(lookback_start)
        window = handle.read(start - lookback_start).decode("utf-8", errors="replace")
        # A BEGIN line can straddle the cut, leaving only a partial marker in
        # the lookback window. Complete the first line of the tail so the
        # marker is seen whole before deciding the state at the boundary.
        handle.seek(start)
        head = handle.read(512).decode("utf-8", errors="replace")
        first_line = head.splitlines()[0] if head.splitlines() else ""
        starts_inside = pem_state(window + first_line)
    handle.seek(start)
    text = mask_unterminated_pem(
        handle.read().decode("utf-8", errors="replace"), starts_inside
    )
    if cut:
        text = "… (start of the output trimmed because there is a lot of it)\n" + text
    return text, cut


def process_group_alive(pgid: int) -> bool:
    """Report whether any process of a command's group still runs."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_process_group(pgid: int) -> None:
    """Kill every process left in a command's group."""
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def captured_text(value: Any) -> str:
    """Decode one captured stream from a finished or timed-out subprocess."""
    if not value:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def tail_text(text: str) -> tuple[str, bool]:
    """Keep the tail of a capture within the byte cap, like the shell runner."""
    if not text:
        return "", False
    data = text.encode("utf-8")
    if len(data) <= COMMAND_MAX_OUTPUT_BYTES:
        return text, False
    return data[-COMMAND_MAX_OUTPUT_BYTES:].decode("utf-8", errors="replace"), True


def run_shell_process(
    command: str, cwd: Path
) -> tuple[int, str, str, bool, bool, int, list[str]]:
    """Run a command with capped output and a hard timeout for the whole process group."""
    started_at = time.perf_counter()
    timed_out = False
    env, injected_secrets = command_environment()
    if not command.strip():
        raise ValueError("Type a command")
    # Agent commands run through the real shell so pipes, redirections, globs
    # and variables behave as typed; approval is the boundary.
    argv = [command_shell(), "-c", command]
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        process = subprocess.Popen(
            argv,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=out_file,
            stderr=err_file,
            env=env,
            start_new_session=True,
        )
        # The group is its own session, so its id is the leader's pid.
        pgid = process.pid
        # A tool deadline (set by run_local_tool from agent_tool_timeout) is the
        # chat limit and replaces the fixed command limit; calls outside a chat
        # turn (scheduler, Discord) still use COMMAND_TIMEOUT_SECONDS.
        tool_deadline = TOOL_DEADLINE.get()
        if tool_deadline is not None:
            timeout_seconds = max(1.0, tool_deadline - time.monotonic())
        else:
            timeout_seconds = COMMAND_TIMEOUT_SECONDS
        deadline = time.monotonic() + timeout_seconds
        # Poll instead of one long wait so a cancelled turn can kill the group
        # immediately; the shell itself gets no chance to ignore the stop.
        while True:
            if tool_cancel_requested():
                log_event(
                    "tool.cancelled",
                    "Killed a running command on cancel",
                    tool="run_command",
                    pgid=pgid,
                )
                kill_process_group(pgid)
                process.wait()
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                kill_process_group(pgid)
                process.wait()
                break
            try:
                process.wait(timeout=min(0.1, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        # A shell that exits still leaves `cmd &` jobs running in the group, and
        # they keep the capture files open. They get the same deadline, then the
        # group is killed so nothing outlives the timeout.
        while process_group_alive(pgid):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                # The shell already exited, so the job outlived the deadline:
                # report it as a timeout instead of the shell's status 0.
                kill_process_group(pgid)
                timed_out = True
                break
            time.sleep(min(0.05, remaining))
        stdout, stdout_cut = read_command_capture(out_file)
        stderr, stderr_cut = read_command_capture(err_file)
    duration_ms = round((time.perf_counter() - started_at) * 1000)
    return (
        process.returncode,
        stdout,
        stderr,
        timed_out,
        stdout_cut or stderr_cut,
        duration_ms,
        injected_secrets,
    )


def parse_tool_request(answer: str) -> dict[str, Any] | None:
    """Return the first tool call found in an AI answer, if any."""
    requests = parse_tool_requests(answer)
    return requests[0] if requests else None


ASCII_LOWERCASE_TABLE = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
)


def tool_call_close(lowered: str, body_start: int) -> int:
    """Find the closing marker that ends a payload, skipping ones inside strings.

    A model that echoes a user message carrying "</tool_call>" inside a JSON
    string used to cut the payload in half at that marker, which lost the whole
    turn. The scan walks the body once and tracks whether it is inside a JSON
    string, so only a marker outside one closes the block. A body that is too
    malformed to track falls back to the first marker, keeping the old repair
    path for a broken payload.
    """
    marker = "</tool_call>"
    in_string = False
    escaped = False
    index = body_start
    while index < len(lowered):
        char = lowered[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif lowered.startswith(marker, index):
            return index
        index += 1
    return lowered.find(marker, body_start)


def tool_call_bodies(answer: str) -> list[str]:
    """Return the body of every <tool_call> block in *answer*.

    Plain marker scanning keeps the work linear, so a reply that repeats
    "<tool_call>" many times cannot make the parser backtrack. Only ASCII
    letters are lowercased: str.lower() can lengthen a character (for example
    U+0130 becomes two characters), which would shift the marker offsets that
    slice *answer*.
    """
    bodies: list[str] = []
    lowered = answer.translate(ASCII_LOWERCASE_TABLE)
    start = 0
    while True:
        open_at = lowered.find("<tool_call>", start)
        if open_at < 0:
            return bodies
        body_start = open_at + len("<tool_call>")
        close_at = tool_call_close(lowered, body_start)
        if close_at < 0:
            # A reply that was cut off, or a model that forgot the closing
            # marker, can still carry a complete payload. Keep the remainder so
            # a whole JSON object runs and a broken one reaches the repair step
            # instead of being printed to the user as raw text.
            bodies.append(answer[body_start:])
            return bodies
        bodies.append(answer[body_start:close_at])
        start = close_at + len("</tool_call>")


def parse_tool_requests(answer: str) -> list[dict[str, Any]]:
    """Parse every tool call so multiple Skill files can be inspected in one turn."""
    if not isinstance(answer, str):
        return []
    # A marker scan instead of a DOTALL regular expression: the answer is shared
    # with the model, so a pathological reply must not be able to backtrack.
    matches = tool_call_bodies(answer)
    if not matches:
        return []
    requests = []
    for raw_request in matches:
        try:
            request = json.loads(raw_request.strip())
        except json.JSONDecodeError as exc:
            log_event(
                "tool.parse_failed", "Could not parse the tool_call", error=str(exc)
            )
            raise ValueError("Invalid tool_call format") from exc
        tool_request = normalize_tool_payload(request)
        log_event(
            "tool.request",
            f"The AI requested {tool_request['name']}",
            tool=tool_request["name"],
        )
        requests.append(tool_request)
    return requests


def normalize_tool_payload(request: Any) -> dict[str, Any]:
    """Coerce the payload shapes small models emit into name + arguments.

    A weaker model sometimes answers with ``{"command": "curl ..."}`` (no tool
    name) or puts the arguments next to the name instead of inside
    ``arguments``. Refusing those used to cost the user the whole turn, so an
    unnamed command becomes ``run_command`` and loose keys become the argument
    object. Every tool still passes the approval step before it runs.
    """
    if not isinstance(request, dict):
        raise ValueError("Invalid tool_call payload")
    name = request.get("name")
    arguments = request.get("arguments")
    if not isinstance(name, str) or not name.strip():
        command = request.get("command")
        if isinstance(command, str) and command.strip():
            return {"name": "run_command", "arguments": {"command": command}}
        raise ValueError("Invalid tool_call payload")
    if not isinstance(arguments, dict):
        arguments = {
            key: value
            for key, value in request.items()
            if key not in {"name", "arguments"}
        }
    return {"name": name.strip(), "arguments": arguments}


def normalize_question_request(arguments: Any) -> dict[str, Any]:
    """Validate an ask_user call into the question and its choices.

    A weak model sometimes labels choices with an object instead of a string, so
    both shapes are read. A question with fewer than two distinct short choices
    is rejected: the page must never draw an unusable card.
    """
    if not isinstance(arguments, dict):
        raise ValueError("ask_user needs a question and options")
    question = str(arguments.get("question") or "").strip()[:500]
    raw_options = arguments.get("options")
    if isinstance(raw_options, dict):
        raw_options = list(raw_options.values())
    if not isinstance(raw_options, list):
        raw_options = []
    options: list[str] = []
    for item in raw_options:
        if isinstance(item, dict):
            item = item.get("label") or item.get("text") or ""
        label = " ".join(str(item or "").split())[:200]
        if label and label not in options:
            options.append(label)
        if len(options) == 8:
            break
    if not question or len(options) < 2:
        raise ValueError("ask_user needs a question and at least two choices")
    return {"question": question, "options": options}


def has_tool_marker(answer: str) -> bool:
    """Report whether an answer still contains a tool-call marker."""
    return isinstance(answer, str) and "<tool_call>" in answer.translate(
        ASCII_LOWERCASE_TABLE
    )


def strip_tool_markers(answer: str) -> str:
    """Remove tool-call protocol text from an answer meant for the user.

    A marker scan instead of a DOTALL regular expression, for the same reason as
    tool_call_bodies(): the model's reply must not be able to make the parser
    backtrack. A dangling marker drops everything after it, because that tail is
    the unreadable call itself.
    """
    if not isinstance(answer, str):
        return ""
    if not has_tool_marker(answer):
        return answer
    lowered = answer.translate(ASCII_LOWERCASE_TABLE)
    pieces: list[str] = []
    start = 0
    while True:
        open_at = lowered.find("<tool_call>", start)
        if open_at < 0:
            pieces.append(answer[start:])
            break
        pieces.append(answer[start:open_at])
        # Use the string-aware scan so a "</tool_call>" echoed inside the JSON
        # payload (for example a command that prints it) does not cut the block
        # in half and leave raw JSON on screen.
        close_at = tool_call_close(lowered, open_at + len("<tool_call>"))
        if close_at < 0:
            break
        start = close_at + len("</tool_call>")
    return "".join(pieces).strip()
