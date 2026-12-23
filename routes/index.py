"""Routes for the chat page (index) and the API it uses.

The handlers were split out of app.py so the page-specific code stays in one
place; shared helpers, settings, history and the Flask app remain in app.py,
which registers this blueprint.
"""

from core import live
from core.agents_md import (
    AGENTS_MD_MAX_BYTES,
    read_agents_md,
    save_agents_md,
)
from core.boolean import parse_bool
from flask import (
    Blueprint,
    Response,
    abort,
    copy_current_request_context,
    jsonify,
    render_template,
    redirect,
    request,
    send_from_directory,
    stream_with_context,
)

from core import memory
from core.auth import current_auth_session, no_store
from core.chat_guard import (
    answer_issues,
    chat_answer_repair_instruction,
    declines_work,
    mentions_work_mode,
    has_next_step,
    requests_work,
    safe_chat_answer,
)
from core.config import (
    AGENT_CONTINUE_MAX_CHARS,
    AGENT_CONTINUE_MAX_MESSAGES,
    AGENT_MAX_ROUNDS,
    AGENTS_MD_FILE,
    APPROVAL_PLACEHOLDER,
    APPROVAL_TTL_SECONDS,
    is_approval_placeholder,
    ASSET_CACHE_CONTROL,
    HISTORY_ROOT,
    LOG_FILE,
    PAGE_ASSETS,
    PROJECT_ROOT,
    SERVER_CONTROL_LOG,
    SERVER_SCRIPT,
    SETTINGS_FILE,
    TEMPLATES_ROOT,
    TOOL_ALIASES,
    TOOL_CALL_REPAIR_INSTRUCTION,
    TOOL_MAX_WRITE_BYTES,
)
from core.env import env_int
from core.eval import runner as eval_runner
from core.eval import schema as eval_schema
from core.eval import store as eval_store
from core.eval.schema import EvalValidationError
from core.connectors import (
    connector_payload,
    remove_connector,
    save_connector,
)
from core.context import (
    COMPACT_KEEP_RECENT,
    COMPACT_SUMMARY_MAX_CHARS,
    COMPACT_SUMMARY_MAX_TOKENS,
    COMPACT_SYSTEM_PROMPT,
    compaction_transcript,
    context_report,
)
from core.history import (
    HISTORY_LOCK,
    HistoryConflict,
    HistoryInvalidSource,
    HistoryLocked,
    _write_history_record,
    append_history_messages,
    find_history_file,
    read_history_file,
    remove_history_message,
    save_history,
    save_work_handoff,
)
from core.http_cache import compress_response
from core.log import APP_LOGS, APP_LOG_LOCK, last_seq, log_event
from core.mcp.config import masked_mcp_servers, normalize_mcp_servers
from core.mcp.manager import mcp_manager
from core.mcp.protocol import McpError
from core.messages import normalize_language, request_language, status_message
from core.model_cache import MODEL_LIST_ERROR_LOGGED, forget_model_names
from core.prompts import build_system_prompt
from core.provider_catalog import PROVIDER_LABELS, PROVIDERS, provider_catalog_payload
from core.providers import (
    CUT_FINISH_REASONS,
    GEMINI_DECISION_MODEL,
    GEMINI_DEFAULT_AGENT,
    GEMINI_LIVE_FALLBACK_MODEL,
    PROVIDER_CANCEL,
    PROVIDER_NETWORK_ERRORS,
    ProviderCancelled,
    ProviderEmptyResponse,
    ProviderReply,
    STATUS_CACHE,
    call_provider,
    call_provider_reply,
    clean_messages,
    gemini_capabilities,
    gemini_post,
    get_api_key,
    key_is_configured,
    provider_readiness,
    safe_stored_api_key,
)
from core.ratelimit import rate_limit_response
from core.redaction import mask_url_credentials, redact_secrets, redact_command_output
from core.settings import secret_values
from core.runtime import APP_STARTED_AT, SERVER_JOB, SERVER_JOB_LOCK
from core.schedule_store import (
    SCHEDULE_LOCK,
    load_schedules,
    save_schedules,
    validate_cron,
)
from core.task_queue_store import (
    TASK_QUEUE_LIMIT,
    TaskQueueFull,
    approval_hold_active,
    cancel_action_for_running,
    clear_approval_hold as clear_task_queue_approval_hold,
    clear_conversation as clear_task_queue_conversation,
    clear_waiting as clear_task_queue_waiting,
    complete_running as complete_task_queue_running,
    edit_task as edit_task_queue_item,
    enqueue_task as enqueue_task_queue_item,
    fail_running as fail_task_queue_running,
    list_queue_conversation_ids,
    move_task as move_task_queue_item,
    move_task_to_index as move_task_queue_item_to_index,
    pop_next_task,
    recover_stale_running,
    remove_task as remove_task_queue_item,
    request_cancel_running,
    replace_waiting as replace_task_queue_waiting,
    retry_task as retry_task_queue_item,
    set_approval_hold as set_task_queue_approval_hold,
    set_paused as set_task_queue_paused,
    task_queue_state,
    valid_conversation_id as valid_task_queue_conversation_id,
)
from core.settings import (
    SETTINGS_LOCK,
    get_discord_token,
    load_settings,
    normalize_provider,
    stored_api_keys,
    stored_custom_api_keys,
)
from core.skills import list_skills, read_skill, save_skill, skill_path
from core.usage import summarize_usage, usage_cutoff
from core.tls import (
    TLS_ENV_LOCK,
    apply_tls_environment,
    configured_certificate_pair,
    server_tls_state,
    update_env_file,
)
from core.tools import (
    TOOL_CANCEL,
    approval_required_tools,
    consume_tool_approval,
    discard_tool_approvals,
    has_tool_marker,
    machine_access_enabled,
    normalize_key_names,
    normalize_question_request,
    parse_tool_requests,
    request_tool_approval,
    run_local_tool,
    strip_tool_markers,
    tool_definitions,
    tool_error,
)
from core.update_job import (
    UpdateJobError,
    normalize_update_target,
    start_update_job,
    update_auto_state,
    update_build_info,
    update_check_state,
    update_job_snapshot,
    update_log_tail,
    update_script_ready,
)
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
import uuid
from pathlib import Path
import re
import requests
from routes.shared import (
    apply_settings_update,
    error_response,
    gemini_agent_answer,
    gemini_error_detail,
    models_response,
)
from services.discord_bot import discord_status
from services.scheduler import (
    SCHEDULE_RUNNING,
    SCHEDULE_RUNNING_LOCK,
    execute_schedule,
    redeliver_discord,
)
import shlex
import shutil
import subprocess
import threading
import time
from typing import Any

index_bp = Blueprint("index", __name__)

# The chat box offers two modes: manual asks before every tool call, auto runs
# the tool inside the turn. Older settings files still carry "ask" and "fast"
# from the three-mode version, so they map onto the two modes instead of
# falling back to a prompt the user did not choose.
COMMAND_MODE_ALIASES = {
    "ask": "manual",
    "manual": "manual",
    "auto": "auto",
    "fast": "auto",
}


def normalize_command_mode(value: Any) -> str:
    """Map a requested command mode to ``manual`` or ``auto``."""
    return COMMAND_MODE_ALIASES.get(str(value or "").strip().lower(), "manual")


@index_bp.get("/api/evals/suites")
def evals_suites_get():
    """List the local evaluation suites and their case counts."""
    limited = rate_limit_response("eval")
    if limited:
        return limited
    language = request_language()
    try:
        return jsonify({"items": eval_schema.list_suites()})
    except OSError as exc:
        log_event(
            "eval.suites_failed",
            "Could not list evaluation suites",
            error=redact_secrets(str(exc))[:300],
        )
        return jsonify({"error": status_message(language, "eval_run_failed")}), 500


@index_bp.get("/api/evals/runs")
def evals_runs_get():
    """List saved evaluation run summaries, newest first."""
    limited = rate_limit_response("eval")
    if limited:
        return limited
    language = request_language()
    try:
        return jsonify({"items": eval_store.list_runs()})
    except OSError as exc:
        log_event(
            "eval.runs_failed",
            "Could not list evaluation runs",
            error=redact_secrets(str(exc))[:300],
        )
        return jsonify({"error": status_message(language, "eval_run_failed")}), 500


@index_bp.get("/api/evals/runs/<run_id>")
def evals_run_get(run_id):
    """Return one saved evaluation run."""
    limited = rate_limit_response("eval")
    if limited:
        return limited
    try:
        return jsonify(eval_store.load_run(run_id))
    except (FileNotFoundError, ValueError):
        return jsonify(
            {"error": status_message(request_language(), "eval_run_not_found")}
        ), 404
    except OSError as exc:
        log_event(
            "eval.load_failed",
            "Could not load an evaluation run",
            error=redact_secrets(str(exc))[:300],
        )
        return jsonify(
            {"error": status_message(request_language(), "eval_run_failed")}
        ), 500


@index_bp.post("/api/evals/run")
def evals_run_post():
    """Run one evaluation suite with a bounded number of cases."""
    # A run calls a provider and can cost money, so it uses the stricter
    # provider-test budget instead of the read-only eval budget.
    limited = rate_limit_response("test")
    if limited:
        return limited
    language = request_language()
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(
            {
                "error": status_message(
                    language, "eval_invalid", detail="JSON object required"
                )
            }
        ), 400
    suite_ref = body.get("suite")
    if not isinstance(suite_ref, str) or not suite_ref.strip():
        return jsonify({"error": status_message(language, "eval_suite_required")}), 400
    provider = body.get("provider")
    if provider is not None:
        if not isinstance(provider, str) or provider.strip() not in PROVIDERS:
            return jsonify(
                {"error": status_message(language, "eval_invalid", detail="provider")}
            ), 400
        provider = provider.strip() or None
    model = body.get("model")
    if model is not None:
        if not isinstance(model, str) or len(model.strip()) > 200:
            return jsonify(
                {"error": status_message(language, "eval_invalid", detail="model")}
            ), 400
        model = model.strip() or None
    try:
        suite = eval_schema.load_suite(suite_ref)
        result = eval_runner.run_suite(
            suite,
            provider=provider,
            model=model,
            max_cases=eval_schema.MAX_CASES_API,
        )
        result = eval_store.save_run(result)
    except FileNotFoundError:
        return jsonify({"error": status_message(language, "eval_suite_not_found")}), 404
    except EvalValidationError as exc:
        detail = redact_secrets(str(exc))[:200]
        log_event(
            "eval.invalid",
            "Rejected an invalid evaluation request",
            error=detail,
        )
        return jsonify(
            {"error": status_message(language, "eval_invalid", detail=detail)}
        ), 400
    except Exception as exc:
        log_event(
            "eval.failed",
            "Could not run the evaluation suite",
            error=redact_secrets(str(exc))[:300],
        )
        return jsonify({"error": status_message(language, "eval_run_failed")}), 500
    log_event(
        "eval.run",
        "Ran an evaluation suite",
        suite=result.get("suite_id"),
        run_id=result.get("run_id"),
        status=result.get("status"),
    )
    response_result = dict(result)
    generic_case_error = status_message(language, "eval_run_failed")
    response_result["results"] = [
        {
            **item,
            "error": (generic_case_error if item.get("error") else ""),
        }
        if isinstance(item, dict)
        else item
        for item in (result.get("results") or [])
    ]
    return jsonify(response_result)


@index_bp.get("/api/tools")
def tools_get():
    """List the local tools, their scope, and the approval policy of a mode.

    ``approval_required`` follows :func:`_tool_needs_approval`, the same rule the
    tool endpoints enforce: manual mode asks before a tool that can change the
    machine, auto mode only asks for a tool whose policy is "always". Pass
    ``?mode=auto`` (or ``command_mode=auto``) to describe another mode; without
    it the saved ``command_mode`` applies.
    """
    settings = load_settings()
    command_mode = normalize_command_mode(
        request.args.get("mode")
        or request.args.get("command_mode")
        or settings.get("command_mode", "manual")
    )
    machine_access = machine_access_enabled(settings)
    # Auto mode runs a tool inside the turn, so nothing stops for an approval.
    required = {
        name
        for name in approval_required_tools(settings)
        if _tool_needs_approval(name, settings, command_mode)
    }
    mcp_tool_rows: list[dict[str, Any]] = []
    try:
        for item in mcp_manager.tool_definitions(settings):
            name = str(item.get("name") or "")
            if name:
                mcp_tool_rows.append(
                    {
                        "name": name,
                        "mcp": True,
                        "approval_required": _tool_needs_approval(
                            name, settings, command_mode
                        ),
                    }
                )
    except Exception as exc:  # noqa: BLE001 - keep local tools listed
        log_event(
            "mcp.discovery_failed",
            "Could not list MCP tools",
            error=redact_secrets(str(exc))[:200],
        )
    return jsonify(
        {
            "scope": "machine" if machine_access else str(PROJECT_ROOT),
            "machine_access": machine_access,
            "command_mode": command_mode,
            "modes": ["manual", "auto"],
            "tools": [
                {"name": "list_files", "approval_required": "list_files" in required},
                {"name": "read_file", "approval_required": "read_file" in required},
                {"name": "write_file", "approval_required": "write_file" in required},
                {"name": "run_command", "approval_required": "run_command" in required},
                {
                    "name": "create_skill",
                    "approval_required": "create_skill" in required,
                },
                {
                    "name": "update_agents_md",
                    "approval_required": "update_agents_md" in required,
                },
                {
                    "name": "create_schedule",
                    "approval_required": "create_schedule" in required,
                },
                {
                    "name": "list_schedules",
                    "approval_required": "list_schedules" in required,
                },
                {
                    "name": "update_schedule",
                    "approval_required": "update_schedule" in required,
                },
                {
                    "name": "get_settings",
                    "approval_required": "get_settings" in required,
                },
                {
                    "name": "update_settings",
                    "approval_required": "update_settings" in required,
                },
                # ask_user only shows choices in the chat, so it never needs an approval.
                {"name": "ask_user", "approval_required": False},
                {
                    "name": "execute_command",
                    "alias_for": "run_command",
                    "approval_required": "run_command" in required,
                },
                *mcp_tool_rows,
            ],
        }
    )


def _tool_needs_approval(
    name: str, settings: dict[str, Any], command_mode: str
) -> bool:
    """Whether one tool call still needs a fresh approval in this mode.

    Manual mode gates every tool in the approval set, while auto mode only stops
    for a tool whose policy is "always". The tool endpoints and both chat routes
    share this rule, so a request cannot pick the cheaper of two behaviours.
    """
    canonical_name = TOOL_ALIASES.get(name, name)
    policies = settings.get("tool_approval_policies", {}) or {}
    if canonical_name.startswith("mcp__"):
        # External MCP tools ask for approval by default even in auto mode;
        # only an explicit per-tool "never" policy lets one run without it.
        return policies.get(canonical_name) != "never"
    if canonical_name not in approval_required_tools(settings):
        return False
    return command_mode == "manual" or policies.get(canonical_name) == "always"


def _gated_tool_call(
    tool_requests: list[dict[str, Any]],
    settings: dict[str, Any],
    command_mode: str,
) -> dict[str, Any] | None:
    """Return the first call in a batch that still needs an approval."""
    return next(
        (
            item
            for item in tool_requests
            if _tool_needs_approval(item["name"], settings, command_mode)
        ),
        None,
    )


SENSITIVE_ARGUMENT_PARTS = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
)


def _redacted_argument_value(
    value: Any, secrets_found: list[str], key: str = ""
) -> Any:
    """Redact one nested tool argument value for the approval card."""
    if isinstance(value, dict):
        return {
            str(name): _redacted_argument_value(item, secrets_found, str(name))
            for name, item in list(value.items())[:100]
        }
    if isinstance(value, list):
        return [_redacted_argument_value(item, secrets_found) for item in value[:100]]
    if isinstance(value, str):
        lowered = key.lower()
        if any(part in lowered for part in SENSITIVE_ARGUMENT_PARTS):
            return "••••••••"
        redacted = redact_command_output(value, secrets_found)
        if key == "command":
            redacted = mask_url_credentials(redacted)
        return redacted if len(redacted) <= 2000 else redacted[:2000] + "…"
    return value


def _redacted_arguments(arguments: Any, secrets_found: list[str]) -> dict[str, Any]:
    """Copy tool arguments with secrets masked, for display only."""
    if not isinstance(arguments, dict):
        return {}
    display = _redacted_argument_value(arguments, secrets_found)
    return display if isinstance(display, dict) else {}


def _approval_response(
    tool_request: dict[str, Any],
    *,
    provider: str,
    model: str,
    usage: dict[str, Any] | None,
    reasoning_parts: list[str],
    request_secrets: list[str],
    started_at: float,
    turn_id: str = "",
) -> dict[str, Any]:
    """Build the page's approval card for one tool call, with a fresh token."""
    approval_id, approval_expires_at = request_tool_approval(
        tool_request["name"], tool_request["arguments"]
    )
    # A command that waits is this device's business too, not only the page
    # that started the turn.
    _approvals_changed()
    return {
        "answer": APPROVAL_PLACEHOLDER,
        "provider": provider,
        # The card shows the masked copy; the raw request stays in the payload
        # because the approve button sends it back to run the tool.
        "tool_request": tool_request,
        "tool_request_display": {
            **tool_request,
            "arguments": _redacted_arguments(
                tool_request.get("arguments"), request_secrets
            ),
        },
        "approval_id": approval_id,
        # The client needs the expiry to only offer the button while the token
        # can still be redeemed (e.g. after a reload), and the matching server
        # clock reading lets a browser whose clock is off compute that lifetime.
        "approval_expires_at": approval_expires_at,
        "server_time": approval_expires_at - APPROVAL_TTL_SECONDS,
        "duration_ms": round((time.perf_counter() - started_at) * 1000),
        "usage": usage,
        "reasoning": redact_command_output(
            "\n\n".join(reasoning_parts), request_secrets
        ),
        "model": model,
        "turn_id": turn_id,
    }


@index_bp.post("/api/tools/execute")
def tools_execute():
    """Execute a local tool call after validating its approval token."""
    limited = rate_limit_response("tools")
    if limited:
        return limited
    body = request.get_json(silent=True) or {}
    name = body.get("name")
    arguments = body.get("arguments", {})
    approval_id = body.get("approval_id")
    if not isinstance(name, str) or not isinstance(arguments, dict):
        log_event("tool.invalid", "Invalid tool payload")
        return jsonify(
            {
                "ok": False,
                "error": status_message(request_language(), "tool_invalid_payload"),
            }
        ), 400
    # The page's approve button sends no mode, so it keeps redeeming its token;
    # a body that names auto mode still needs one for an "always" tool.
    saved_settings = load_settings()
    command_mode = normalize_command_mode(
        body.get("command_mode")
        or body.get("mode")
        or saved_settings.get("command_mode", "manual")
    )
    needs_approval = _tool_needs_approval(name, saved_settings, command_mode)
    approved = command_mode == "auto" and not needs_approval
    if needs_approval:
        approved = consume_tool_approval(approval_id, name, arguments)
        if not approved:
            log_event(
                "tool.denied",
                f"Denied {name} because there is no valid approval",
                tool=name,
            )
            return jsonify(
                {
                    "ok": False,
                    "error": status_message(
                        request_language(), "tool_approval_invalid"
                    ),
                }
            ), 403
    try:
        result = run_local_tool(name, arguments, approved=approved)
        # An approved tool card is followed by a page continuation turn that
        # carries the tool result. Hold the queue from the moment the token is
        # spent until that turn registers, so the worker cannot slip in while
        # the page clears the card and sends the result.
        conversation_id = body.get("conversation_id")
        if (
            approved
            and needs_approval
            and isinstance(conversation_id, str)
            and set_task_queue_approval_hold(conversation_id)
        ):
            notify_task_queue_worker()
        return jsonify({"ok": True, "result": result})
    except (
        FileNotFoundError,
        PermissionError,
        ValueError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        log_event("tool.error", f"{name} failed", tool=name, error=str(exc))
        # ``approved`` means the single-use token was already consumed above, so
        # the client must ask for a new approval instead of offering a retry
        # with a token this endpoint will reject. Keep the exception detail in
        # the server log; the response uses a localized generic error.
        return jsonify(
            {
                "ok": False,
                "error": status_message(request_language(), "tool_failed"),
                "approval_consumed": approved,
            }
        ), 400


@index_bp.get("/api/logs")
def logs_get():
    """Return the in-memory diagnostic log entries.

    With ``?after=<seq>`` only the records written after that number come back,
    so an open log view appends new lines instead of replacing its whole list.
    """
    after_arg = request.args.get("after")
    after: int | None = None
    if after_arg is not None:
        try:
            after = int(after_arg)
        except ValueError:
            after = None
    with APP_LOG_LOCK:
        items = [
            item
            for item in APP_LOGS
            if isinstance(item.get("seq"), (int, float))
            and not isinstance(item.get("seq"), bool)
        ]
        newest = last_seq()
    if after is not None:
        items = [item for item in items if item["seq"] > after]
    return jsonify({"items": items, "last_seq": newest})


@index_bp.delete("/api/logs")
def logs_delete():
    """Delete the persisted log file and clear the in-memory view."""
    try:
        with APP_LOG_LOCK:
            deleted = len(APP_LOGS)
            APP_LOGS.clear()
            LOG_FILE.unlink(missing_ok=True)
    except OSError:
        return jsonify(
            {
                "ok": False,
                "error": status_message(request_language(), "log_clear_failed"),
            }
        ), 500
    return jsonify({"ok": True, "deleted": deleted})


@index_bp.get("/api/schedules")
def schedules_get():
    """List scheduled jobs and the server timezone."""
    # Load the jobs before the running snapshot, so a job that starts or ends
    # between the two cannot be marked with the wrong state.
    items = load_schedules()
    with SCHEDULE_RUNNING_LOCK:
        running = set(SCHEDULE_RUNNING)
    for item in items:
        item["running"] = str(item.get("id") or "") in running
    return jsonify({"items": items, "timezone": datetime.now().astimezone().tzname()})


@index_bp.post("/api/schedules")
def schedules_create():
    """Create a scheduled job from the settings UI payload."""
    body = request.get_json(silent=True) or {}
    name = str(body.get("name", "")).strip()
    prompt = str(body.get("prompt", "")).strip()
    if not name or not prompt:
        return jsonify(
            {"error": status_message(request_language(), "schedule_name_required")}
        ), 400
    try:
        schedule = validate_cron(body.get("schedule", ""))
    except (TypeError, ValueError):
        return jsonify(
            {"error": status_message(request_language(), "schedule_invalid")}
        ), 400
    provider = str(body.get("provider", "")).strip().lower()
    if provider and provider not in PROVIDERS:
        return jsonify(
            {"error": status_message(request_language(), "schedule_provider_invalid")}
        ), 400
    model = str(body.get("model", "")).strip()[:200]
    if provider and not model:
        return jsonify(
            {"error": status_message(request_language(), "schedule_model_required")}
        ), 400
    discord_channel_id = str(body.get("discord_channel_id", "")).strip()[:30]
    if discord_channel_id and not discord_channel_id.isdigit():
        return jsonify(
            {"error": status_message(request_language(), "schedule_channel_invalid")}
        ), 400
    key_names = normalize_key_names(body.get("key_names"))
    job = {
        "id": str(uuid.uuid4()),
        "name": name[:100],
        "schedule": schedule,
        "prompt": prompt[:10_000],
        "provider": provider,
        "model": model,
        "discord_channel_id": discord_channel_id,
        "key_names": key_names,
        "enabled": parse_bool(body.get("enabled", True), False),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "last_run_at": None,
        "last_status": None,
        "last_error": "",
    }
    with SCHEDULE_LOCK:
        jobs = load_schedules()
        jobs.append(job)
        save_schedules(jobs)
    return jsonify(job), 201


@index_bp.patch("/api/schedules/<job_id>")
def schedules_update(job_id: str):
    """Update fields of one scheduled job from the settings UI."""
    body = request.get_json(silent=True) or {}
    with SCHEDULE_LOCK:
        jobs = load_schedules()
        job = next((item for item in jobs if item.get("id") == job_id), None)
        if not job:
            return jsonify(
                {"error": status_message(request_language(), "schedule_not_found")}
            ), 404
        if "schedule" in body:
            try:
                job["schedule"] = validate_cron(body["schedule"])
            except (TypeError, ValueError):
                return jsonify(
                    {"error": status_message(request_language(), "schedule_invalid")}
                ), 400
        if "name" in body:
            job["name"] = str(body["name"]).strip()[:100] or job.get("name", "")
        if "prompt" in body:
            job["prompt"] = str(body["prompt"]).strip()[:10_000]
        if "provider" in body or "model" in body:
            provider = (
                str(body.get("provider", job.get("provider", ""))).strip().lower()
            )
            if provider and provider not in PROVIDERS:
                return jsonify(
                    {
                        "error": status_message(
                            request_language(), "schedule_provider_invalid"
                        )
                    }
                ), 400
            if provider != job.get("provider") and "model" not in body:
                # The old model belongs to the old provider.
                model = ""
            else:
                model = str(body.get("model", job.get("model", ""))).strip()[:200]
            if provider and not model:
                return jsonify(
                    {
                        "error": status_message(
                            request_language(), "schedule_model_required"
                        )
                    }
                ), 400
            job["provider"] = provider
            job["model"] = model
        if "discord_channel_id" in body:
            discord_channel_id = str(body["discord_channel_id"]).strip()[:30]
            if discord_channel_id and not discord_channel_id.isdigit():
                return jsonify(
                    {
                        "error": status_message(
                            request_language(), "schedule_channel_invalid"
                        )
                    }
                ), 400
            job["discord_channel_id"] = discord_channel_id
        if "key_names" in body:
            job["key_names"] = normalize_key_names(body["key_names"])
        if "enabled" in body:
            job["enabled"] = parse_bool(body["enabled"], job.get("enabled", True))
        save_schedules(jobs)
    return jsonify(job)


@index_bp.post("/api/schedules/<job_id>/run")
def schedules_run(job_id: str):
    """Start a scheduled job immediately in a background thread."""
    jobs = load_schedules()
    job = next((item for item in jobs if item.get("id") == job_id), None)
    if not job:
        return jsonify(
            {"error": status_message(request_language(), "schedule_not_found")}
        ), 404
    with SCHEDULE_RUNNING_LOCK:
        if job_id in SCHEDULE_RUNNING:
            return jsonify(
                {"error": status_message(request_language(), "schedule_running")}
            ), 409
        SCHEDULE_RUNNING.add(job_id)
    try:
        threading.Thread(target=execute_schedule, args=(job,), daemon=True).start()
    except Exception:
        with SCHEDULE_RUNNING_LOCK:
            SCHEDULE_RUNNING.discard(job_id)
        raise
    return jsonify({"ok": True, "job_id": job_id}), 202


@index_bp.delete("/api/schedules/<job_id>")
def schedules_delete(job_id: str):
    """Delete one scheduled job by id."""
    with SCHEDULE_LOCK:
        jobs = load_schedules()
        remaining = [job for job in jobs if job.get("id") != job_id]
        if len(remaining) == len(jobs):
            return jsonify(
                {"error": status_message(request_language(), "schedule_not_found")}
            ), 404
        save_schedules(remaining)
    return jsonify({"ok": True})


@index_bp.post("/api/schedules/<job_id>/discord/redeliver")
def schedules_redeliver_discord(job_id: str):
    """Redeliver the last completed scheduled job's answer to Discord.

    The stored answer is reused: the job is not rerun and its tools are not
    executed again. Only a job whose last Discord delivery failed can be
    redelivered this way.
    """
    ok, error = redeliver_discord(job_id)
    if not ok:
        status = 404 if error == "schedule_not_found" else 400
        return jsonify({"error": status_message(request_language(), error)}), status
    return jsonify({"ok": True})


@index_bp.get("/api/memory/status")
def memory_status_get():
    """Report the memory engine state, counts and capabilities."""
    status = memory.status(load_settings())
    # The report carries the memory engine's Base URL, which can hold the same
    # credentials as the chat URL; mask it the way /api/settings does.
    if isinstance(status, dict):
        status["base_url"] = mask_url_credentials(status.get("base_url"))
    return jsonify(status)


@index_bp.get("/api/memory/entries")
def memory_entries_get():
    """List promoted memories and the newest dream log text."""
    return jsonify({"items": memory.entries(), "dreams": memory.recent_dreams()})


@index_bp.post("/api/memory/run")
def memory_run_post():
    """Run the consolidation phases now, optionally as a dry run."""
    limited = rate_limit_response("chat")
    if limited:
        return limited
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        body = {}
    language = request_language()
    dry_run = parse_bool(body.get("dry_run"), False)
    try:
        result = memory.run(
            trigger="manual",
            dry_run=dry_run,
            settings=load_settings(),
            language=language,
        )
        return jsonify(_safe_memory_run_result(result))
    except RuntimeError as exc:
        if str(exc) == "memory_busy":
            return jsonify({"error": status_message(language, "memory_busy")}), 409
        # The reason goes to the log only: an exception message can carry
        # paths, request ids and key fragments that must not reach the page.
        log_event(
            "memory.error", "Memory run failed", error=redact_secrets(str(exc))[:300]
        )
        return jsonify({"error": status_message(language, "memory_run_failed")}), 500
    except Exception as exc:  # noqa: BLE001 - details go to the log, not the page
        log_event(
            "memory.error", "Memory run failed", error=redact_secrets(str(exc))[:300]
        )
        return jsonify({"error": status_message(language, "memory_run_failed")}), 500


@index_bp.delete("/api/memory/entries/<memory_id>")
def memory_entry_delete(memory_id: str):
    """Forget one promoted memory in both tiers."""
    language = request_language()
    try:
        removed = memory.forget(memory_id)
    except RuntimeError as exc:
        if str(exc) == "memory_busy":
            return jsonify({"error": status_message(language, "memory_busy")}), 409
        return jsonify({"error": status_message(language, "memory_forget_failed")}), 500
    except OSError:
        return jsonify({"error": status_message(language, "memory_forget_failed")}), 500
    if not removed:
        return jsonify({"error": status_message(language, "memory_not_found")}), 404
    live.publish("memory")
    return jsonify({"ok": True})


@index_bp.put("/api/memory/entries/<memory_id>/pin")
def memory_entry_pin(memory_id: str):
    """Pin or unpin one memory so the entry cap never evicts it."""
    language = request_language()
    body = request.get_json(silent=True) or {}
    # A valid JSON array or number is truthy but has no .get(): treat it as an
    # invalid payload instead of raising AttributeError and returning 500.
    if not isinstance(body, dict):
        body = {}
    pinned = body.get("pinned")
    if not isinstance(pinned, bool):
        return jsonify({"error": status_message(language, "memory_pin_invalid")}), 400
    try:
        updated = memory.pin(memory_id, pinned)
    except RuntimeError as exc:
        if str(exc) == "memory_busy":
            return jsonify({"error": status_message(language, "memory_busy")}), 409
        return jsonify({"error": status_message(language, "memory_pin_failed")}), 500
    except OSError:
        return jsonify({"error": status_message(language, "memory_pin_failed")}), 500
    if not updated:
        return jsonify({"error": status_message(language, "memory_not_found")}), 404
    live.publish("memory")
    return jsonify({"ok": True, "pinned": pinned})


@index_bp.post("/api/memory/reindex")
def memory_reindex_post():
    """Reset the SQLite index; the next consolidation run rebuilds it."""
    language = request_language()
    try:
        return jsonify(memory.reindex())
    except RuntimeError:
        return jsonify({"error": status_message(language, "memory_busy")}), 409
    except Exception as exc:  # noqa: BLE001 - detail goes to the log, not the page
        return error_response(
            language,
            "memory_reindex_failed",
            exc=exc,
            event="memory.error",
            message="Memory index rebuild failed",
        )


@index_bp.get("/templates/<page>/<path:filename>")
def page_asset(page: str, filename: str):
    """Serve the CSS/JS stored beside a page template.

    Only known page folders and the .css/.js extensions are exposed, so the
    Jinja templates themselves can never be downloaded.
    """
    relative_path = Path(filename)
    if (
        page not in PAGE_ASSETS
        or relative_path.is_absolute()
        or ".." in relative_path.parts
        or relative_path.suffix.lower() not in {".css", ".js"}
    ):
        abort(404)
    # Conditional evaluation is deferred to compress_response: the file's identity
    # validators must not decide the response before the encoding is chosen.
    response = send_from_directory(TEMPLATES_ROOT / page, filename, conditional=False)
    # send_from_directory streams the file; the body must be readable here so it
    # can be gzipped before it travels over the slow link.
    response.direct_passthrough = False
    cache_key = None
    immutable = False
    try:
        asset_path = TEMPLATES_ROOT / page / relative_path
        stat = asset_path.stat()
        cache_key = (
            str(asset_path),
            stat.st_mtime_ns,
            stat.st_size,
        )
        # Only asset_url() URLs carry the file's current mtime and may be cached
        # forever. Nested files (@import "./settings.css", import "./i18n.js")
        # must revalidate, or a deploy never reaches a browser that cached them.
        immutable = request.args.get("v") == str(stat.st_mtime_ns)
    except OSError:
        cache_key = None
    response.headers["Cache-Control"] = ASSET_CACHE_CONTROL if immutable else "no-cache"
    return compress_response(response, cache_key, accept_ranges=True)


@index_bp.get("/")
def index():
    """Render the chat page, whose switch picks chat or work mode."""
    # The approval marker is stored verbatim so the server can recognise it, and
    # the page needs the exact text to show a translated line instead.
    return render_template(
        "index/index.html",
        approval_placeholder=APPROVAL_PLACEHOLDER,
    )


@index_bp.get("/agents")
def agents():
    """Send the retired agent URL to the chat page.

    The chat page now owns both modes behind its conversation switch. History
    records keep their kind, so old agent conversations still open there.
    """
    return redirect("/", code=302)


@index_bp.get("/api/settings")
def settings_get():
    """Return settings with secrets masked for the settings UI."""
    settings = load_settings()
    provider = normalize_provider(settings.get("provider"))
    key = get_api_key(provider, settings)
    safe = {
        key_: value
        for key_, value in settings.items()
        if key_
        not in {
            "api_keys",
            "api_key",
            "discord_token",
            "custom_api_keys",
            "connectors",
            "mcp_servers",
        }
    }
    safe["mcp_servers"] = masked_mcp_servers(settings)
    # A Base URL can carry credentials (https://user:token@host/v1); the page
    # only needs the endpoint, so the userinfo stays on the server.
    safe["base_url"] = mask_url_credentials(safe.get("base_url"))
    memory_settings = safe.get("memory")
    if isinstance(memory_settings, dict):
        # The memory engine can run on its own endpoint, which can carry the
        # same kind of credentials, so it is masked the same way.
        safe["memory"] = {
            **memory_settings,
            "base_url": mask_url_credentials(memory_settings.get("base_url")),
        }
    safe["provider"] = provider
    safe["api_key"] = "" if not key else "••••••••"
    safe["has_api_key"] = bool(key)
    safe["key_providers"] = [
        name for name in PROVIDERS if key_is_configured(name, settings)
    ]
    # Names are safe to show; the values must never leave the server.
    safe["custom_api_keys"] = [
        {"name": name} for name in stored_custom_api_keys(settings)
    ]
    discord_token = get_discord_token(settings)
    safe["discord_token"] = "••••••••" if discord_token else ""
    safe["has_discord_token"] = bool(discord_token)
    # The page renders its provider selectors from this catalog, so the server
    # stays the only place that knows a provider's label and endpoint.
    safe["providers"] = provider_catalog_payload()
    safe["discord_status"] = discord_status()
    safe["available_skills"] = [
        {"name": item["name"], "description": item["description"]}
        for item in list_skills()
    ]
    return jsonify(safe)


@index_bp.get("/api/connectors")
def connectors_get():
    """List the connector catalog and the connection state of each service."""
    return jsonify({"items": connector_payload()})


@index_bp.put("/api/connectors/<service_id>")
def connector_put(service_id: str):
    """Save a service token, or update its enable flag, without returning it."""
    body = request.get_json(silent=True) or {}
    token = body.get("token")
    enabled = body.get("enabled")
    if token is not None and not isinstance(token, str):
        return jsonify(
            {"error": status_message(request_language(), "connector_invalid")}
        ), 400
    if enabled is not None and not isinstance(enabled, bool):
        return jsonify(
            {"error": status_message(request_language(), "connector_invalid")}
        ), 400
    try:
        item = save_connector(service_id, token=token, enabled=enabled)
    except LookupError:
        return jsonify(
            {"error": status_message(request_language(), "connector_not_found")}
        ), 404
    except ValueError:
        return jsonify(
            {"error": status_message(request_language(), "connector_invalid")}
        ), 400
    return jsonify({"ok": True, "item": item})


@index_bp.delete("/api/connectors/<service_id>")
def connector_delete(service_id: str):
    """Disconnect a service and delete its stored token."""
    try:
        remove_connector(service_id)
    except LookupError:
        return jsonify(
            {"error": status_message(request_language(), "connector_not_found")}
        ), 404
    return jsonify({"ok": True})


@index_bp.get("/api/mcp/status")
def mcp_status_get():
    """Report configured MCP servers and their cached tool lists, masked."""
    return jsonify(mcp_manager.status(load_settings()))


@index_bp.post("/api/mcp/<server_id>/test")
def mcp_test_post(server_id: str):
    """Handshake with one MCP server and list its tools without saving."""
    limited = rate_limit_response("test")
    if limited:
        return limited
    settings = load_settings()
    servers = normalize_mcp_servers(settings.get("mcp_servers"))
    if server_id not in servers:
        return jsonify(
            {"error": status_message(request_language(), "mcp_not_found")}
        ), 404
    try:
        result = mcp_manager.test_server(server_id, settings)
        return jsonify({"ok": True, "server": result})
    except McpError as exc:
        safe_detail = redact_secrets(exc.message)[:200]
        log_event(
            "mcp.test_failed",
            "MCP server test failed",
            server=server_id,
            category=exc.category,
            error=safe_detail,
        )
        return jsonify(
            {
                "ok": False,
                "error": status_message(
                    request_language(), "mcp_test_failed", detail=safe_detail
                ),
            }
        ), 502


@index_bp.post("/api/mcp/<server_id>/refresh")
def mcp_refresh_post(server_id: str):
    """Drop the cached tool list of one MCP server and fetch it again."""
    limited = rate_limit_response("tools")
    if limited:
        return limited
    settings = load_settings()
    servers = normalize_mcp_servers(settings.get("mcp_servers"))
    if server_id not in servers:
        return jsonify(
            {"error": status_message(request_language(), "mcp_not_found")}
        ), 404
    try:
        result = mcp_manager.refresh_server(server_id, settings)
        return jsonify({"ok": True, "server": result})
    except McpError as exc:
        safe_detail = redact_secrets(exc.message)[:200]
        log_event(
            "mcp.refresh_failed",
            "MCP tool refresh failed",
            server=server_id,
            category=exc.category,
            error=safe_detail,
        )
        return jsonify(
            {
                "ok": False,
                "error": status_message(
                    request_language(), "mcp_refresh_failed", detail=safe_detail
                ),
            }
        ), 502


def summarize_tool_activity(days: Any) -> list[dict[str, Any]]:
    """Summarise the tool calls in the in-memory log for the dashboard.

    ``tool.call`` records already carry the tool, its duration and whether it
    succeeded, so the dashboard needs no second ledger. The log stores every
    detail as text, so the numbers are parsed back here.
    """
    cutoff = usage_cutoff(days)
    with APP_LOG_LOCK:
        records = list(APP_LOGS)
    rows: dict[str, dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict) or record.get("event") != "tool.call":
            continue
        try:
            when = datetime.fromisoformat(str(record.get("time") or ""))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.astimezone()
        if when < cutoff:
            continue
        details = record.get("details")
        if not isinstance(details, dict):
            continue
        tool = str(details.get("tool") or "").strip()
        if not tool:
            continue
        row = rows.setdefault(
            tool,
            {"tool": tool, "calls": 0, "failures": 0, "total_ms": 0, "max_ms": 0},
        )
        row["calls"] += 1
        if str(details.get("ok")).lower() == "false":
            row["failures"] += 1
        try:
            duration = max(0, int(float(str(details.get("duration_ms") or 0))))
        except ValueError:
            duration = 0
        row["total_ms"] += duration
        row["max_ms"] = max(row["max_ms"], duration)
    result = []
    for row in rows.values():
        total = row.pop("total_ms")
        row["avg_ms"] = round(total / row["calls"]) if row["calls"] else 0
        result.append(row)
    result.sort(key=lambda item: (-item["calls"], item["tool"]))
    return result


@index_bp.get("/api/usage")
def usage_get():
    """Return the token usage ledger for the dashboard.

    ``?days=`` accepts the four windows the page offers (1, 7, 14, 30); any
    other value falls back to a week so a hand-edited URL cannot ask for an
    unbounded scan the chart cannot draw.
    """
    report = summarize_usage(request.args.get("days"))
    report["tools"] = summarize_tool_activity(request.args.get("days"))
    for key in ("by_model", "by_provider"):
        for row in report[key]:
            provider = row.get("provider") or "unknown"
            row["provider_label"] = PROVIDER_LABELS.get(provider, provider)
    return jsonify(report)


@index_bp.get("/api/skills")
def skills_get():
    """List the available skills: metadata and resource files, not bodies."""
    return jsonify({"items": list_skills()})


@index_bp.get("/api/skills/<name>")
def skill_get(name: str):
    """Return one skill's SKILL.md content and its resource files by name."""
    try:
        return jsonify(read_skill(name))
    except FileNotFoundError:
        return jsonify(
            {"error": status_message(request_language(), "skill_not_found")}
        ), 404
    except (OSError, ValueError):
        return jsonify(
            {"error": status_message(request_language(), "skill_read_failed")}
        ), 400


@index_bp.post("/api/skills")
def skills_create():
    """Create a new skill from the settings UI payload."""
    body = request.get_json(silent=True) or {}
    try:
        result = run_local_tool(
            "create_skill",
            {
                "name": body.get("name", ""),
                "description": body.get("description", ""),
                "content": body.get("content", ""),
                "files": body.get("files"),
            },
            approved=True,
        )
        return jsonify(result), 201
    except (OSError, PermissionError, ValueError):
        return jsonify(
            {"error": status_message(request_language(), "skill_create_failed")}
        ), 400


@index_bp.put("/api/skills/<name>")
def skills_update(name: str):
    """Replace one skill's SKILL.md, keeping its frontmatter valid."""
    body = request.get_json(silent=True) or {}
    content = body.get("content", "")
    if (
        not isinstance(content, str)
        or not content.strip()
        or len(content.encode("utf-8")) > TOOL_MAX_WRITE_BYTES
    ):
        return jsonify(
            {"error": status_message(request_language(), "skill_content_invalid")}
        ), 400
    try:
        path = skill_path(name)
        if not path.exists():
            return jsonify(
                {"error": status_message(request_language(), "skill_not_found")}
            ), 404
        # A null description stays None on purpose: save_skill() then keeps the
        # description already in the document instead of writing "None".
        saved = save_skill(
            name, description=body.get("description", ""), content=content
        )
        return jsonify(
            {"ok": True, "name": saved["name"], "description": saved["description"]}
        )
    except (OSError, ValueError):
        return jsonify(
            {"error": status_message(request_language(), "skill_save_failed")}
        ), 400


@index_bp.delete("/api/skills/<name>")
def skills_delete(name: str):
    """Delete a skill folder by name."""
    try:
        path = skill_path(name)
        if not path.exists():
            return jsonify(
                {"error": status_message(request_language(), "skill_not_found")}
            ), 404
        shutil.rmtree(path.parent)
        return jsonify({"ok": True, "name": path.parent.name})
    except (OSError, ValueError):
        return jsonify(
            {"error": status_message(request_language(), "skill_delete_failed")}
        ), 400


@index_bp.get("/api/agents-md")
def agents_md_get():
    """Return the host AGENTS.md content for the Settings editor."""
    try:
        content = read_agents_md()
    except (OSError, ValueError, PermissionError):
        return jsonify(
            {"error": status_message(request_language(), "agents_md_read_failed")}
        ), 400
    return jsonify(
        {
            "content": content,
            "path": str(AGENTS_MD_FILE),
            "max_bytes": AGENTS_MD_MAX_BYTES,
        }
    )


@index_bp.put("/api/agents-md")
def agents_md_put():
    """Save the host AGENTS.md content from the Settings editor."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("content"), str):
        return jsonify(
            {"error": status_message(request_language(), "agents_md_content_invalid")}
        ), 400
    try:
        saved = save_agents_md(body["content"])
    except ValueError:
        return jsonify(
            {"error": status_message(request_language(), "agents_md_content_invalid")}
        ), 400
    except (OSError, PermissionError):
        return jsonify(
            {"error": status_message(request_language(), "agents_md_save_failed")}
        ), 400
    log_event(
        "agents_md.saved",
        "Saved host AGENTS.md from the settings page",
        path=saved["path"],
        bytes=saved["bytes"],
    )
    return jsonify({"ok": True, "path": saved["path"], "bytes": saved["bytes"]})


@index_bp.get("/api/status")
def status_get():
    """Report whether the selected provider/model is actually usable.

    ``provider`` and ``model`` probe another target without saving it, so the
    page can say whether the fallback model it would retry on works (the same
    read-only check the Discord commands make). Nothing from the query string
    is persisted.
    """
    settings = load_settings()
    probe_provider = request.args.get("provider")
    if probe_provider:
        settings["provider"] = normalize_provider(probe_provider)
    probing = bool(probe_provider) or "model" in request.args
    if probing:
        # An explicit probe can make the server call the provider with an
        # arbitrary model name; keep that at probe volume instead of the
        # cached, lenient saved-model answer below.
        limited = rate_limit_response("probe")
        if limited:
            return limited
    if "model" in request.args:
        settings["model"] = str(request.args.get("model") or "").strip()[:200]
    # Only an explicit probe demands that the model exists in the provider's
    # list; the saved-model answer stays lenient so the chat retry and its
    # fallback are not blocked by a model that disappeared from a listing.
    return jsonify(
        provider_readiness(
            settings,
            normalize_language(request.args.get("lang")),
            verify_model=probing,
        )
    )


@index_bp.get("/api/history")
def history_list():
    """Return history summaries sorted by most recently updated."""
    records = []
    # Each sidebar lists only its own mode's conversations: chat and work share
    # the history folder but not the list. Records written before the split
    # carry no kind and belong to plain chat.
    requested_kind = str(request.args.get("kind") or "").strip().lower()
    if requested_kind not in {"chat", "agent"}:
        requested_kind = ""
    # The same conversation can exist more than once when an older build wrote a
    # relative path under history/history. Keep only the newest copy per id so
    # the sidebar never lists one conversation twice.
    positions = {}
    if HISTORY_ROOT.exists():
        for path in HISTORY_ROOT.rglob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeError):
                continue
            if not isinstance(record, dict):
                # A stray list/scalar JSON file must not break the whole list.
                continue
            if requested_kind and str(record.get("kind") or "chat") != requested_kind:
                continue
            item = {
                key: record.get(key)
                for key in (
                    "id",
                    "title",
                    "created_at",
                    "updated_at",
                    "locked",
                    "pinned",
                    "kind",
                )
            }
            identity = item.get("id")
            if isinstance(identity, str) and identity:
                position = positions.get(identity)
                if position is not None:
                    if str(item.get("updated_at") or "") >= str(
                        records[position].get("updated_at") or ""
                    ):
                        records[position] = item
                    continue
                positions[identity] = len(records)
            records.append(item)
    # A record whose timestamp is missing or null must not break the whole list.
    records.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
    return jsonify({"items": records})


@index_bp.get("/api/history/<conversation_id>")
def history_get(conversation_id: str):
    """Return one full conversation record by id."""
    path = find_history_file(conversation_id)
    if not path or not path.exists():
        return jsonify(
            {"error": status_message(request_language(), "history_not_found")}
        ), 404
    record = read_history_file(path)
    if record is None:
        return jsonify(
            {"error": status_message(request_language(), "history_corrupt")}
        ), 409
    payload = dict(record)
    # A pending approval restored from disk needs the server clock to be
    # measured against; the browser clock cannot be trusted for that.
    payload["server_time"] = int(time.time())
    return jsonify(payload)


def _task_queue_conversation_exists(conversation_id: str) -> bool:
    path = find_history_file(conversation_id)
    return bool(path and path.exists())


def _task_queue_error(key: str, status: int, **kwargs: Any):
    return jsonify({"error": status_message(request_language(), key, **kwargs)}), status


@index_bp.get("/api/history/<conversation_id>/queue")
def history_queue_get(conversation_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    return no_store(jsonify(task_queue_state(conversation_id)))


@index_bp.post("/api/history/<conversation_id>/queue/items")
def history_queue_enqueue(conversation_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    body = request.get_json(silent=True) or {}
    try:
        state = enqueue_task_queue_item(
            conversation_id,
            {
                "text": body.get("text"),
                "attachment": body.get("attachment"),
                "skills": body.get("skills"),
            },
        )
    except TaskQueueFull:
        return _task_queue_error("queue_full", 409, limit=TASK_QUEUE_LIMIT)
    except ValueError:
        return _task_queue_error("queue_invalid", 400)
    notify_task_queue_worker()
    return jsonify(state)


@index_bp.put("/api/history/<conversation_id>/queue")
def history_queue_replace(conversation_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    body = request.get_json(silent=True) or {}
    try:
        state = replace_task_queue_waiting(
            conversation_id,
            body.get("items"),
            parse_bool(body.get("paused"), False),
        )
    except ValueError:
        return _task_queue_error("queue_invalid", 400)
    notify_task_queue_worker()
    return jsonify(state)


@index_bp.patch("/api/history/<conversation_id>/queue")
def history_queue_pause(conversation_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    body = request.get_json(silent=True) or {}
    if "paused" not in body:
        return _task_queue_error("queue_invalid", 400)
    state = set_task_queue_paused(
        conversation_id, parse_bool(body.get("paused"), False)
    )
    notify_task_queue_worker()
    return jsonify(state)


@index_bp.delete("/api/history/<conversation_id>/queue")
def history_queue_clear(conversation_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    state = clear_task_queue_waiting(conversation_id)
    notify_task_queue_worker()
    return jsonify(state)


@index_bp.delete("/api/history/<conversation_id>/queue/items/<item_id>")
def history_queue_item_remove(conversation_id: str, item_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    state = remove_task_queue_item(conversation_id, item_id)
    if state is None:
        return _task_queue_error("queue_item_not_found", 404)
    notify_task_queue_worker()
    return jsonify(state)


@index_bp.post("/api/history/<conversation_id>/queue/items/<item_id>/edit")
def history_queue_item_edit(conversation_id: str, item_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    body = request.get_json(silent=True) or {}
    if not str(body.get("text") or "").strip():
        return _task_queue_error("queue_text_empty", 400)
    state = edit_task_queue_item(conversation_id, item_id, body.get("text"))
    if state is None:
        return _task_queue_error("queue_item_not_found", 404)
    return jsonify(state)


@index_bp.post("/api/history/<conversation_id>/queue/items/<item_id>/move")
def history_queue_item_move(conversation_id: str, item_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    body = request.get_json(silent=True) or {}
    if "index" in body:
        index = body.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            return _task_queue_error("queue_invalid", 400)
        try:
            state = move_task_queue_item_to_index(conversation_id, item_id, index)
        except ValueError:
            return _task_queue_error("queue_invalid", 400)
    else:
        offset = body.get("offset")
        if isinstance(offset, bool) or offset not in {-1, 1}:
            return _task_queue_error("queue_invalid", 400)
        state = move_task_queue_item(conversation_id, item_id, int(offset))
    if state is None:
        return _task_queue_error("queue_item_not_found", 404)
    return jsonify(state)


@index_bp.post("/api/history/<conversation_id>/queue/items/<item_id>/retry")
def history_queue_item_retry(conversation_id: str, item_id: str):
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    state = retry_task_queue_item(conversation_id, item_id)
    if state is None:
        return _task_queue_error("queue_item_not_found", 404)
    notify_task_queue_worker()
    return jsonify(state)


@index_bp.post("/api/history/<conversation_id>/queue/running/<action>")
def history_queue_running_action(conversation_id: str, action: str):
    if action not in {"stop", "skip"}:
        return _task_queue_error("queue_invalid", 400)
    if not _task_queue_conversation_exists(conversation_id):
        return _task_queue_error("queue_not_found", 404)
    turn_id = request_cancel_running(conversation_id, action)
    if not turn_id:
        return _task_queue_error("queue_running_not_found", 404)
    _cancel_agent_turn(turn_id)
    log_event(
        "queue.running_cancel",
        "Asked a running queued task to stop",
        conversation=conversation_id,
        turn_id=turn_id,
        action=action,
    )
    notify_task_queue_worker()
    return jsonify(task_queue_state(conversation_id))


@index_bp.post("/api/history/<conversation_id>/approvals/clear")
def history_clear_approval(conversation_id: str):
    """Clear a used or rejected approval token from one stored message.

    The chat page keeps the token in its message metadata so a reload can offer
    the button again. Once the token is consumed the stored copy has to go as
    well, otherwise reopening the conversation offers a dead approval.
    """
    body = request.get_json(silent=True) or {}
    message_id = body.get("message_id")
    if not isinstance(message_id, str) or not message_id:
        return jsonify(
            {
                "ok": False,
                "error": status_message(
                    request_language(), "history_message_id_required"
                ),
            }
        ), 400
    # find_history_file already rejects anything that is not a conversation id.
    with HISTORY_LOCK:
        path = find_history_file(conversation_id)
        if not path or not path.exists():
            return jsonify(
                {
                    "ok": False,
                    "error": status_message(request_language(), "history_not_found"),
                }
            ), 404
        record = read_history_file(path)
        if record is None:
            return jsonify(
                {
                    "ok": False,
                    "error": status_message(request_language(), "history_corrupt"),
                }
            ), 409
        stored = (
            record.get("messages") if isinstance(record.get("messages"), list) else []
        )
        cleared = False
        for message in stored:
            if not isinstance(message, dict) or message.get("message_id") != message_id:
                continue
            # question_request is cleared the same way once the user picks an
            # answer, so reopening the chat never offers stale choices.
            for key in (
                "tool_request",
                "approval_id",
                "approval_expires_at",
                "approval_deadline",
                "question_request",
            ):
                if message.pop(key, None) is not None:
                    cleared = True
        if cleared:
            # Only a single-use token is removed, so a locked conversation can
            # still be cleaned up without changing its content.
            _write_history_record(path, record)
            _approvals_changed()
        return jsonify({"ok": True, "cleared": cleared})


@index_bp.patch("/api/history/<conversation_id>")
def history_update(conversation_id: str):
    """Rename, lock, or pin one conversation record."""
    with HISTORY_LOCK:
        path = find_history_file(conversation_id)
        if not path or not path.exists():
            return jsonify(
                {"error": status_message(request_language(), "history_not_found")}
            ), 404
        record = read_history_file(path)
        if record is None:
            return jsonify(
                {"error": status_message(request_language(), "history_corrupt")}
            ), 409
        body = request.get_json(silent=True) or {}
        if record.get("locked") and {"title", "messages", "compaction"} & set(body):
            return jsonify(
                {"error": status_message(request_language(), "history_locked_edit")}
            ), 423
        if "title" in body:
            title = str(body["title"]).strip()
            if title:
                record["title"] = title[:100]
        if "locked" in body:
            record["locked"] = parse_bool(body["locked"], bool(record.get("locked")))
        if "pinned" in body:
            record["pinned"] = parse_bool(body["pinned"], bool(record.get("pinned")))
        if "messages" in body:
            new_messages = body.get("messages")
            if not isinstance(new_messages, list):
                return jsonify(
                    {"error": status_message(request_language(), "history_invalid")}
                ), 400
            if len(new_messages) > 5000:
                return jsonify(
                    {
                        "error": status_message(
                            request_language(), "history_too_many_messages"
                        )
                    }
                ), 400
            # "divider" is a stored transcript marker (for example a stop the
            # user requested); it carries a short kind in content and never
            # reaches a provider.
            safe_roles = {"user", "assistant", "divider"}
            stored_messages = (
                record.get("messages")
                if isinstance(record.get("messages"), list)
                else []
            )
            stored_by_id = {
                str(message.get("message_id")): message
                for message in stored_messages
                if isinstance(message, dict) and message.get("message_id")
            }
            sanitized_messages = []
            for item in new_messages:
                if not isinstance(item, dict):
                    return jsonify(
                        {
                            "error": status_message(
                                request_language(), "history_invalid_message"
                            )
                        }
                    ), 400
                role = str(item.get("role", "")).strip().lower()
                content = item.get("content")
                if role not in safe_roles:
                    return jsonify(
                        {
                            "error": status_message(
                                request_language(), "history_unsupported_role"
                            )
                        }
                    ), 400
                if not isinstance(content, str):
                    return jsonify(
                        {
                            "error": status_message(
                                request_language(), "history_invalid_message"
                            )
                        }
                    ), 400
                message_id = item.get("message_id")
                if isinstance(message_id, str) and message_id in stored_by_id:
                    # Keep the metadata already stored for this message (its
                    # attachments, model, pending approval, ...) and update the
                    # text that was edited instead of discarding it.
                    entry = dict(stored_by_id[message_id])
                    entry["role"] = role
                    entry["content"] = content[:20000]
                else:
                    entry = {"role": role, "content": content[:20000]}
                    if isinstance(message_id, str) and message_id.strip():
                        entry["message_id"] = message_id.strip()[:100]
                    # A reordered transcript can insert an assistant answer with
                    # its model, usage or approval metadata. Keep durable fields
                    # the same way an append does; the browser-only approval
                    # deadline is recalculated from the server clock.
                    for key, value in item.items():
                        if key in {
                            "role",
                            "content",
                            "message_id",
                            "approval_deadline",
                        }:
                            continue
                        entry[key] = value
                # An automatic turn is stored but hidden from the transcript; a
                # prompt edit must not make it visible again.
                if item.get("hidden") is True:
                    entry["hidden"] = True
                sanitized_messages.append(entry)
            # Editing a prompt replaces the stored list with the sanitized one.
            record["messages"] = sanitized_messages
            record["updated_at"] = (
                datetime.now().astimezone().isoformat(timespec="seconds")
            )
        if "compaction" in body:
            # The briefing lives beside the messages: the transcript stays
            # readable while the provider receives the compressed context.
            compaction = body.get("compaction")
            if compaction is None:
                record.pop("compaction", None)
            elif isinstance(compaction, dict):
                summary = compaction.get("summary")
                through = compaction.get("through")
                if (
                    not isinstance(summary, str)
                    or isinstance(through, bool)
                    or not isinstance(through, int)
                    or not 0 <= through <= 5000
                ):
                    return jsonify(
                        {"error": status_message(request_language(), "history_invalid")}
                    ), 400
                stored = {
                    "summary": summary[:20000],
                    "through": through,
                    "at": str(compaction.get("at") or "")[:64],
                }
                covered = compaction.get("covered")
                if (
                    isinstance(covered, int)
                    and not isinstance(covered, bool)
                    and covered >= 0
                ):
                    stored["covered"] = min(covered, 5000)
                before = compaction.get("before")
                if (
                    isinstance(before, int)
                    and not isinstance(before, bool)
                    and before >= 0
                ):
                    stored["before"] = before
                record["compaction"] = stored
            else:
                return jsonify(
                    {"error": status_message(request_language(), "history_invalid")}
                ), 400
        if "compaction_count" in body:
            count = body.get("compaction_count")
            if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                record["compaction_count"] = min(count, 10_000)
        _write_history_record(path, record)
        return jsonify(record)


@index_bp.delete("/api/history/<conversation_id>")
def history_delete(conversation_id: str):
    """Delete one conversation record unless it is locked."""
    with HISTORY_LOCK:
        path = find_history_file(conversation_id)
        if not path or not path.exists():
            return jsonify(
                {"error": status_message(request_language(), "history_not_found")}
            ), 404
        record = read_history_file(path)
        if record is None:
            return jsonify(
                {"error": status_message(request_language(), "history_corrupt")}
            ), 409
        if record.get("locked"):
            return jsonify(
                {"error": status_message(request_language(), "history_locked_delete")}
            ), 423
        messages = record.get("messages")
        approval_ids = (
            [
                message.get("approval_id")
                for message in messages
                if isinstance(message, dict)
            ]
            if isinstance(messages, list)
            else []
        )
        path.unlink()
    clear_task_queue_conversation(conversation_id)
    # The approval banner reads history records; dropping the file is not
    # enough while the scan cache and pending tokens still remember it.
    discard_tool_approvals(approval_ids)
    _approvals_changed()
    live.publish("history")
    return jsonify({"ok": True})


@index_bp.post("/api/history/<conversation_id>/messages")
def history_append(conversation_id: str):
    """Append messages to a conversation that still exists."""
    body = request.get_json(silent=True) or {}
    messages = body.get("messages")
    generation = body.get("generation")
    if not isinstance(messages, list) or not messages:
        return jsonify(
            {"error": status_message(request_language(), "history_invalid")}
        ), 400
    try:
        record = append_history_messages(conversation_id, messages, generation)
    except HistoryConflict:
        return jsonify(
            {"error": status_message(request_language(), "history_conflict")}
        ), 409
    except HistoryLocked:
        return jsonify(
            {"error": status_message(request_language(), "history_locked_edit")}
        ), 423
    if record is None:
        return jsonify(
            {"error": status_message(request_language(), "history_not_found")}
        ), 404
    _approvals_changed()
    return jsonify(record)


@index_bp.post("/api/history")
def history_save():
    """Store a conversation payload sent by the web UI.

    A work conversation made from a chat names that chat in ``source_id``. The
    chat is then marked with the work record it moved to, and a second request
    for the same chat is refused, whichever device sends it.
    """
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("messages"), list):
        return jsonify(
            {"error": status_message(request_language(), "history_invalid")}
        ), 400
    source_id = body.get("source_id")
    handoff = (
        isinstance(source_id, str) and bool(source_id) and body.get("kind") == "agent"
    )
    try:
        if handoff:
            record, moved_to = save_work_handoff(body, source_id)
            if record is None:
                return jsonify(
                    {
                        "error": status_message(
                            request_language(), "history_handoff_exists"
                        ),
                        "work_id": moved_to,
                    }
                ), 409
            return jsonify(record)
        saved = save_history(body)
        # A saved message can carry a waiting approval, and the page that saved
        # it is not the only one that must see it.
        _approvals_changed()
        return jsonify(saved)
    except HistoryInvalidSource:
        return jsonify(
            {"error": status_message(request_language(), "history_source_invalid")}
        ), 400
    except HistoryLocked:
        return jsonify(
            {"error": status_message(request_language(), "history_locked_save")}
        ), 423


TITLE_INPUT_MAX_LENGTH = 4000
TITLE_MAX_LENGTH = 100
# A reasoning model spends its output budget on thoughts before it writes the
# title. At 200 tokens both a Gemini thinking model and an OpenAI-compatible
# reasoning model can answer finishReason=length with no text at all, which is
# how every title request used to end in a 502. 1024 covers the reasoning of a
# one-line summary; a non-reasoning model still stops as soon as the title is
# written, so the larger cap costs nothing extra.
TITLE_MAX_OUTPUT_TOKENS = 1024
# If a model still reasons past the first budget, one retry gets real headroom
# on the same model before the configured fallback is used.
TITLE_RETRY_OUTPUT_TOKENS = 2048


def trim_title_tail(title: str) -> str:
    """Drop trailing whitespace and separators from a model-written title.

    A regex such as ``[\\s.,;:!?]+$`` backtracks polynomially on a reply that
    ends with many separators, and the reply is model output the user cannot
    control, so the tail is trimmed with one linear scan instead.
    """
    end = len(title)
    while end and (title[end - 1].isspace() or title[end - 1] in ".,;:!?"):
        end -= 1
    return title[:end]


def clean_generated_title(answer: str) -> str:
    """Turn a model reply into one plain title line without decoration."""
    line = next(
        (row.strip() for row in str(answer or "").splitlines() if row.strip()), ""
    )
    title = re.sub(r"\s+", " ", line).strip().strip("`*_\"'“”‘’ ")
    # Unwrap quotes first, otherwise "Title: ..." keeps its prefix.
    title = re.sub(
        r"^(?:title|หัวข้อ|หัวเรื่อง)\s*[:：-]\s*", "", title, flags=re.IGNORECASE
    )
    title = trim_title_tail(title)
    # Decoration can sit outside the final punctuation ("**Title**."), so the
    # trim runs after the punctuation is gone as well.
    title = title.strip("`*_\"'“”‘’ ")
    title = trim_title_tail(title)
    return title[:TITLE_MAX_LENGTH]


def summarize_conversation_title(
    question: str,
    language: str,
    settings: dict[str, Any],
    max_output_tokens: int = TITLE_MAX_OUTPUT_TOKENS,
) -> str:
    """Ask the configured model for a short title that names the question."""
    if language == "th":
        instruction = (
            "คุณเป็นผู้ตั้งชื่อบทสนทนา สรุปข้อความแรกของผู้ใช้เป็นหัวข้อสั้น ๆ ที่บอกเนื้อหาจริง "
            "ใช้ภาษาไทย ความยาวไม่เกิน 60 ตัวอักษร ห้ามใส่เครื่องหมายคำพูด ห้ามมีเครื่องหมายวรรคตอนท้าย "
            "ห้ามขึ้นต้นด้วย 'หัวข้อ:' และห้ามตอบคำถาม ตอบเฉพาะหัวข้อเท่านั้น"
        )
    else:
        instruction = (
            "You name chat conversations. Summarise the user's first message into one short, specific "
            "title that names its actual subject. Use English. At most 10 words, no quotes, no ending "
            "punctuation, no prefix such as 'Title:', and never answer the message. Reply with the title only."
        )
    title_settings = dict(settings)
    # A title is a single cheap line: no thinking request, and an output cap
    # with enough room for a reasoning model's thoughts before the title.
    title_settings["thinking_level"] = "off"
    title_settings["max_tokens"] = min(
        max(int(title_settings.get("max_tokens") or 0), 64), max_output_tokens
    )
    title_settings["temperature"] = 0.2
    answer, _usage = call_provider(
        [
            {"role": "system", "content": instruction},
            {"role": "user", "content": question},
        ],
        title_settings,
    )
    return clean_generated_title(answer)


TITLE_FALLBACK_STATUSES = {400, 404, 429, 500, 502, 503, 504}


def title_fallback_settings(settings: dict[str, Any]) -> dict[str, Any] | None:
    """Return the configured fallback target, mirroring the chat retry rules."""
    if not settings.get("fallback_enabled"):
        return None
    model = str(settings.get("fallback_model") or "").strip()
    if not model:
        return None
    provider = normalize_provider(settings.get("fallback_provider"))
    primary_provider = normalize_provider(settings.get("provider"))
    if (
        provider == primary_provider
        and model == str(settings.get("model") or "").strip()
    ):
        return None
    fallback = dict(settings)
    # A Base URL belongs to the primary provider, so it cannot follow the retry.
    if provider != primary_provider:
        fallback["base_url"] = ""
    fallback["provider"] = provider
    fallback["model"] = model
    return fallback


def title_budget_truncated(exc: Exception) -> bool:
    """Return whether an empty reply used up the whole output budget.

    OpenAI-compatible endpoints report ``length`` and Gemini reports
    ``MAX_TOKENS``; both mean the model ran out of room, not that the request
    itself was invalid.
    """
    finish_reason = str(getattr(exc, "finish_reason", "") or "").strip().lower()
    return finish_reason in {"length", "max_tokens"}


def request_conversation_title(
    question: str, language: str, settings: dict[str, Any]
) -> str:
    """Summarise the question, retrying on the fallback model like /api/chat.

    A busy primary model (503/429) would otherwise leave every new chat with the
    raw first message as its title, even though a working fallback is configured.
    A reasoning model that spends the whole title budget on thoughts is handled
    the same way: one attempt with more room, then the configured fallback.
    """
    try:
        return summarize_conversation_title(question, language, settings)
    except (requests.HTTPError, ProviderEmptyResponse) as exc:
        if isinstance(exc, ProviderEmptyResponse):
            if not title_budget_truncated(exc):
                raise
            log_event(
                "title.grow_budget",
                "The title reply used its whole output budget, retrying with more room",
                finish_reason=str(exc.finish_reason or ""),
            )
            try:
                return summarize_conversation_title(
                    question, language, settings, TITLE_RETRY_OUTPUT_TOKENS
                )
            except (requests.HTTPError, ProviderEmptyResponse) as retry_exc:
                exc = retry_exc
        if isinstance(exc, ProviderEmptyResponse):
            if not title_budget_truncated(exc):
                raise exc
            status_code = None
        else:
            status_code = exc.response.status_code if exc.response is not None else None
        fallback = (
            title_fallback_settings(settings)
            if status_code is None or status_code in TITLE_FALLBACK_STATUSES
            else None
        )
        if fallback is None:
            raise exc
        log_event(
            "title.retry",
            "The primary model could not name the conversation, retrying on the fallback",
            status=status_code,
            finish_reason=str(getattr(exc, "finish_reason", "") or ""),
        )
        return summarize_conversation_title(
            question, language, fallback, TITLE_RETRY_OUTPUT_TOKENS
        )


@index_bp.post("/api/history/title")
def history_title():
    """Summarise the first question into a title for a new conversation."""
    limited = rate_limit_response("title")
    if limited:
        return limited
    body = request.get_json(silent=True) or {}
    question = body.get("question")
    if not isinstance(question, str) or not question.strip():
        return jsonify(
            {"error": status_message(request_language(), "chat_message_required")}
        ), 400
    settings = load_settings()
    requested_model = body.get("model")
    if isinstance(requested_model, str) and requested_model.strip():
        settings["model"] = requested_model.strip()[:200]
    language = request_language()
    try:
        title = redact_secrets(
            request_conversation_title(
                question.strip()[:TITLE_INPUT_MAX_LENGTH], language, settings
            )
        )
    except (requests.RequestException, RuntimeError, KeyError, ValueError) as exc:
        log_event(
            "title.failed",
            "Could not summarise a conversation title",
            error=str(exc)[:200],
        )
        return jsonify(
            {"error": status_message(language, "title_generation_failed")}
        ), 502
    if not title:
        log_event("title.empty", "The title summary came back empty")
        return jsonify(
            {"error": status_message(language, "title_generation_failed")}
        ), 502
    return jsonify({"title": title})


@index_bp.get("/api/models")
def models_get():
    """Return provider models, falling back to a static list on failure."""
    limited = rate_limit_response("probe")
    if limited:
        return limited
    settings = load_settings()
    provider = normalize_provider(
        request.args.get("provider", settings.get("provider", "openai"))
    )
    return models_response(provider, settings)


@index_bp.post("/api/models")
def models_post():
    """Return provider models for a key submitted before it is saved."""
    limited = rate_limit_response("probe")
    if limited:
        return limited
    settings = load_settings()
    body = request.get_json(silent=True) or {}
    provider = normalize_provider(
        body.get("provider") or settings.get("provider", "openai")
    )
    base_url = body.get("base_url")
    # An explicit empty string means "use the provider default"; only an
    # omitted base_url leaves the configured value untouched. A masked value is
    # the one the settings page was shown, so it must not replace the real URL.
    if isinstance(base_url, str) and "••" not in base_url:
        settings["base_url"] = base_url.strip()
    submitted_key = body.get("api_key")
    if (
        isinstance(submitted_key, str)
        and submitted_key.strip()
        and submitted_key != "••••••••"
    ):
        keys = stored_api_keys(settings)
        keys[provider] = submitted_key.strip()
        settings["api_keys"] = keys
    return models_response(provider, settings)


@index_bp.put("/api/settings")
def settings_put():
    """Persist editable settings, including the configured fallback provider."""
    with SETTINGS_LOCK:
        return apply_settings_update()


@index_bp.post("/api/settings/test")
def settings_test():
    """Test submitted settings against the provider without saving them."""
    limited = rate_limit_response("test")
    if limited:
        return limited
    settings = load_settings()
    body = request.get_json(silent=True) or {}
    # Test submitted settings without persisting credentials first. This lets
    # the UI validate a new key before it becomes part of the saved settings.
    stored_base_url = settings.get("base_url")
    for key in {
        "provider",
        "model",
        "base_url",
        "system_prompt",
        "temperature",
        "max_tokens",
        "top_p",
        "thinking_level",
    }:
        if key in body:
            settings[key] = body[key]
    if "••" in str(settings.get("base_url") or ""):
        # The page sends back the masked Base URL it was shown; test the real one.
        settings["base_url"] = stored_base_url
    submitted_key = body.get("api_key")
    if (
        isinstance(submitted_key, str)
        and submitted_key.strip()
        and submitted_key != "••••••••"
    ):
        keys = stored_api_keys(settings)
        keys[normalize_provider(settings.get("provider"))] = submitted_key.strip()
        settings["api_keys"] = keys
    provider = normalize_provider(settings.get("provider"))
    STATUS_CACHE.clear()
    try:
        messages = clean_messages(
            [{"role": "user", "content": "Reply with a short OK"}], settings
        )
        answer, _usage = call_provider(messages, settings)
        STATUS_CACHE.clear()
        return jsonify({"ok": True, "answer": answer, "provider": provider})
    except requests.HTTPError as exc:
        detail = ""
        if exc.response is not None:
            try:
                payload = exc.response.json()
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                error = payload.get("error")
                if isinstance(error, dict):
                    detail = str(error.get("message") or "")
                elif isinstance(error, str):
                    detail = error
                else:
                    detail = str(payload.get("message") or "")
            else:
                detail = exc.response.text
            detail = detail[:300]
        api_key = get_api_key(provider, settings)
        message = (
            redact_secrets(detail, api_key=api_key)
            if detail
            else status_message(request_language(), "test_connection_hint")
        )
        return jsonify(
            {
                "ok": False,
                "provider": provider,
                "error": f"{PROVIDER_LABELS[provider]}: {message}",
            }
        ), 502
    except (requests.RequestException, KeyError, IndexError, RuntimeError):
        return jsonify(
            {
                "ok": False,
                "provider": provider,
                "error": status_message(
                    request_language(),
                    "test_connection_failed",
                    label=PROVIDER_LABELS[provider],
                ),
            }
        ), 502


@index_bp.get("/api/gemini/capabilities")
def gemini_capabilities_get():
    """Report which Gemini feature groups the stored key can use."""
    settings = load_settings()
    language = normalize_language(request.args.get("lang"))
    force = request.args.get("refresh") == "1"
    if force:
        limited = rate_limit_response("test")
        if limited:
            return limited
    return jsonify(gemini_capabilities(settings, language, force=force))


@index_bp.post("/api/gemini/decisions")
def gemini_decisions_create():
    """Evaluate structured decision questions with the Gemini Decisions API."""
    body = request.get_json(silent=True)
    language = normalize_language(body.get("lang") if isinstance(body, dict) else None)
    if not isinstance(body, dict):
        return jsonify({"error": status_message(language, "invalid_body")}), 400
    settings = load_settings()
    key = get_api_key("gemini", settings)
    if not key:
        return jsonify({"error": status_message(language, "gemini_key_missing")}), 400
    input_text = body.get("input")
    if isinstance(input_text, list):
        input_text = "\n".join(
            str(part.get("text") or "") for part in input_text if isinstance(part, dict)
        )
    if (
        not isinstance(input_text, str)
        or not input_text.strip()
        or len(input_text) > 32_000
    ):
        return jsonify(
            {"error": status_message(language, "gemini_decisions_invalid")}
        ), 400
    questions = body.get("questions")
    if not isinstance(questions, dict) or not 1 <= len(questions) <= 1000:
        return jsonify(
            {"error": status_message(language, "gemini_decisions_invalid")}
        ), 400
    cleaned: dict[str, Any] = {}
    for question_id, question in questions.items():
        if not isinstance(question_id, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,64}", question_id
        ):
            return jsonify(
                {"error": status_message(language, "gemini_decisions_invalid")}
            ), 400
        if (
            not isinstance(question, dict)
            or not isinstance(question.get("type"), str)
            or question["type"] not in {"noul", "choice", "score"}
        ):
            return jsonify(
                {"error": status_message(language, "gemini_decisions_invalid")}
            ), 400
        instructions = question.get("instructions")
        if not isinstance(instructions, str) or not instructions.strip():
            return jsonify(
                {"error": status_message(language, "gemini_decisions_invalid")}
            ), 400
        criteria = question.get("criteria")
        if question["type"] == "choice":
            if not isinstance(criteria, dict) or not 2 <= len(criteria) <= 255:
                return jsonify(
                    {"error": status_message(language, "gemini_decisions_invalid")}
                ), 400
        elif question["type"] == "score":
            if not isinstance(criteria, list) or not 2 <= len(criteria) <= 255:
                return jsonify(
                    {"error": status_message(language, "gemini_decisions_invalid")}
                ), 400
        item: dict[str, Any] = {
            "type": question["type"],
            "instructions": instructions[:8000],
        }
        if question["type"] == "choice":
            item["criteria"] = {
                str(name)[:128]: str(value)[:2000]
                for name, value in list(criteria.items())[:255]
            }
        elif question["type"] == "score":
            item["criteria"] = [str(value)[:2000] for value in criteria[:255]]
        elif criteria is not None:
            # A yes/no question takes an optional rubric describing what true
            # and false mean; dropping it silently changes the answer.
            wanted = ("true_description", "false_description")
            if not isinstance(criteria, dict) or any(
                criteria.get(key) is not None and not isinstance(criteria.get(key), str)
                for key in wanted
            ):
                return jsonify(
                    {"error": status_message(language, "gemini_decisions_invalid")}
                ), 400
            forwarded = {
                key: criteria[key][:2000]
                for key in wanted
                if isinstance(criteria.get(key), str) and criteria[key].strip()
            }
            if forwarded:
                item["criteria"] = forwarded
        cleaned[question_id] = item
    model = str(
        body.get("model")
        or settings.get("gemini_decision_model")
        or GEMINI_DECISION_MODEL
    )[:100]
    payload = {"model": model, "input": input_text, "questions": cleaned}
    try:
        response = gemini_post("/decisions", settings, key, payload, timeout=90)
        data = response.json()
    except requests.HTTPError as exc:
        detail = gemini_error_detail(exc.response, key)
        return jsonify(
            {"error": status_message(language, "gemini_request_failed", detail=detail)}
        ), 502
    except (requests.RequestException, RuntimeError) as exc:
        detail = str(exc) if isinstance(exc, RuntimeError) else exc.__class__.__name__
        return jsonify(
            {
                "error": status_message(
                    language,
                    "gemini_request_failed",
                    detail=redact_secrets(detail, api_key=key)[:400],
                )
            }
        ), 502
    return jsonify(
        {
            "model": model,
            "answers": data.get("answers") if isinstance(data, dict) else {},
            "usage": data.get("usage") if isinstance(data, dict) else {},
        }
    )


@index_bp.post("/api/gemini/agents")
def gemini_agents_create():
    """Run one managed agent interaction through the Gemini Interactions API."""
    body = request.get_json(silent=True)
    language = normalize_language(body.get("lang") if isinstance(body, dict) else None)
    if not isinstance(body, dict):
        return jsonify({"error": status_message(language, "invalid_body")}), 400
    settings = load_settings()
    key = get_api_key("gemini", settings)
    if not key:
        return jsonify({"error": status_message(language, "gemini_key_missing")}), 400
    agent = str(
        body.get("agent") or settings.get("gemini_agent") or GEMINI_DEFAULT_AGENT
    ).strip()
    prompt = str(body.get("input") or "").strip()
    if (
        not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", agent)
        or not prompt
        or len(prompt) > 20_000
    ):
        return jsonify(
            {"error": status_message(language, "gemini_agents_invalid")}
        ), 400
    environment = str(body.get("environment") or "remote").strip()[:200]
    payload: dict[str, Any] = {
        "agent": agent,
        "input": [{"type": "text", "text": prompt}],
        "environment": {"type": "remote"} if environment == "remote" else environment,
    }
    previous = body.get("previous_interaction_id")
    if isinstance(previous, str) and previous.strip():
        payload["previous_interaction_id"] = previous.strip()[:200]
    try:
        response = gemini_post("/interactions", settings, key, payload, timeout=300)
        data = response.json()
    except requests.HTTPError as exc:
        detail = gemini_error_detail(exc.response, key)
        return jsonify(
            {"error": status_message(language, "gemini_request_failed", detail=detail)}
        ), 502
    except (requests.RequestException, RuntimeError) as exc:
        detail = str(exc) if isinstance(exc, RuntimeError) else exc.__class__.__name__
        return jsonify(
            {
                "error": status_message(
                    language,
                    "gemini_request_failed",
                    detail=redact_secrets(detail, api_key=key)[:400],
                )
            }
        ), 502
    if not isinstance(data, dict):
        return jsonify(
            {
                "error": status_message(
                    language, "gemini_request_failed", detail="empty response"
                )
            }
        ), 502
    steps = data.get("steps")
    answer = gemini_agent_answer(steps)
    if not answer and isinstance(data.get("output_text"), str):
        answer = data["output_text"]
    return jsonify(
        {
            "answer": answer,
            "interaction_id": data.get("id"),
            "environment_id": data.get("environment_id"),
            "steps": steps if isinstance(steps, list) else [],
        }
    )


@index_bp.post("/api/gemini/live-token")
def gemini_live_token():
    """Mint a short-lived Live API token so the browser never sees the API key."""
    body = request.get_json(silent=True)
    language = normalize_language(body.get("lang") if isinstance(body, dict) else None)
    if not isinstance(body, dict):
        return jsonify({"error": status_message(language, "invalid_body")}), 400
    settings = load_settings()
    key = get_api_key("gemini", settings)
    if not key:
        return jsonify({"error": status_message(language, "gemini_key_missing")}), 400
    submitted = body.get("model")
    if isinstance(submitted, str) and submitted.strip():
        model = submitted.strip()[:120]
    else:
        # An explicit empty model is the browser's "Automatic" choice, so the
        # discovered default wins over the saved setting: that setting can
        # point at a model the live catalog no longer offers. A caller that
        # omits the field still gets its saved choice.
        model = (
            ""
            if "model" in body
            else str(settings.get("gemini_live_model") or "").strip()[:120]
        )
        if not model:
            # Prefer a conversational model the key can actually reach; the
            # capability check is cached, so a second Live start is cheap.
            try:
                model = str(
                    gemini_capabilities(settings, language).get("live_default") or ""
                )
            except (requests.RequestException, RuntimeError, ValueError, KeyError):
                model = ""
    if not model or not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", model):
        model = GEMINI_LIVE_FALLBACK_MODEL
    now = datetime.now(timezone.utc)
    payload = {
        "uses": 1,
        "expireTime": (now + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "newSessionExpireTime": (now + timedelta(minutes=1)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }
    try:
        response = gemini_post("/auth_tokens", settings, key, payload, timeout=30)
        data = response.json()
    except requests.HTTPError as exc:
        detail = gemini_error_detail(exc.response, key)
        return jsonify(
            {"error": status_message(language, "gemini_live_failed", detail=detail)}
        ), 502
    except (requests.RequestException, RuntimeError) as exc:
        detail = str(exc) if isinstance(exc, RuntimeError) else exc.__class__.__name__
        return jsonify(
            {
                "error": status_message(
                    language,
                    "gemini_live_failed",
                    detail=redact_secrets(detail, api_key=key)[:400],
                )
            }
        ), 502
    token = data.get("name") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token.strip():
        return jsonify(
            {
                "error": status_message(
                    language, "gemini_live_failed", detail="missing token"
                )
            }
        ), 502
    return jsonify(
        {
            "token": token,
            "model": model,
            "expires_at": payload["expireTime"],
            "ws_url": (
                "wss://generativelanguage.googleapis.com/ws/"
                "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained"
            ),
        }
    )


@index_bp.post("/api/settings/reset")
def settings_reset():
    """Delete the persisted settings file and clear the status cache."""
    if SETTINGS_FILE.exists():
        SETTINGS_FILE.unlink()
    mcp_manager.settings_changed({})
    STATUS_CACHE.clear()
    forget_model_names()
    MODEL_LIST_ERROR_LOGGED.clear()
    return jsonify({"ok": True})


@index_bp.get("/api/server/status")
def server_status():
    """Report the running server, its address, and the saved TLS mode."""
    return no_store(
        jsonify(
            {
                "running": True,
                "pid": os.getpid(),
                "scheme": "https" if request.is_secure else "http",
                "port": env_int("PORT", 5000, 1),
                "url": request.url_root.rstrip("/"),
                "uptime_seconds": max(0, int(time.time() - APP_STARTED_AT)),
                "tls": server_tls_state(),
                "script_available": SERVER_SCRIPT.is_file(),
            }
        )
    )


@index_bp.put("/api/server/tls")
def server_tls_update():
    """Save HTTP/HTTPS mode to .env; the next restart applies it."""
    body = request.get_json(silent=True) or {}
    language = normalize_language(body.get("lang"))
    mode = str(body.get("mode") or "").strip().lower()
    if mode not in {"http", "https"}:
        return jsonify(
            {"ok": False, "error": status_message(language, "tls_invalid_mode")}
        ), 400
    if mode == "http":
        https_kind = "none"
        values = {"AI_WEB_TLS_CERT": "", "AI_WEB_TLS_KEY": "", "AI_WEB_TLS_ADHOC": ""}
    else:
        https_kind = (
            "adhoc"
            if str(body.get("https_kind") or "").strip().lower() == "adhoc"
            else "cert"
        )
        if https_kind == "cert":
            pair = configured_certificate_pair()
            if pair is None:
                return jsonify(
                    {"ok": False, "error": status_message(language, "tls_cert_missing")}
                ), 400
            values = {
                "AI_WEB_TLS_CERT": pair[0],
                "AI_WEB_TLS_KEY": pair[1],
                "AI_WEB_TLS_ADHOC": "",
            }
        else:
            # Keep the certificate pair in .env while ad-hoc mode runs; ad-hoc
            # wins over the pair, so switching back to certificate files still
            # has the same paths instead of losing them.
            pair = configured_certificate_pair()
            values = {
                "AI_WEB_TLS_CERT": pair[0] if pair else "",
                "AI_WEB_TLS_KEY": pair[1] if pair else "",
                "AI_WEB_TLS_ADHOC": "1",
            }
    with TLS_ENV_LOCK:
        try:
            update_env_file(values)
        except OSError as exc:
            return error_response(
                language,
                "env_write_failed",
                exc=exc,
                body={"ok": False},
                event="system.tls_save_failed",
                message="Could not write the TLS mode to .env",
            )
        apply_tls_environment(values)
    log_event(
        "system.tls_saved",
        "Saved the connection mode from the web page",
        mode=mode,
        kind=https_kind,
    )
    return no_store(
        jsonify(
            {
                "ok": True,
                "mode": mode,
                "https_kind": https_kind,
                "restart_required": True,
            }
        )
    )


@index_bp.post("/api/server/action")
def server_action():
    """Start, stop, or restart the server through start_web.sh."""
    body = request.get_json(silent=True) or {}
    language = normalize_language(body.get("lang"))
    action = str(body.get("action") or "").strip().lower()
    if action not in {"start", "stop", "restart"}:
        return jsonify(
            {"ok": False, "error": status_message(language, "server_action_invalid")}
        ), 400
    if not SERVER_SCRIPT.is_file():
        return jsonify(
            {"ok": False, "error": status_message(language, "server_script_missing")}
        ), 400
    with SERVER_JOB_LOCK:
        process = SERVER_JOB.get("process")
        if process is not None and process.poll() is None:
            return jsonify(
                {"ok": False, "error": status_message(language, "server_busy")}
            ), 409
        try:
            SERVER_CONTROL_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(SERVER_CONTROL_LOG, "ab") as handle:
                # stop/restart terminate this process, so wait until this
                # response has been delivered before the server goes away.
                command = [
                    "bash",
                    "-c",
                    f"sleep 2; exec {shlex.quote(str(SERVER_SCRIPT))} --{action}",
                ]
                child = subprocess.Popen(
                    command,
                    cwd=str(PROJECT_ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except OSError as exc:
            return error_response(
                language,
                "server_action_failed",
                exc=exc,
                body={"ok": False},
                event="system.server_action_failed",
                message="Could not start the server control command",
            )
        SERVER_JOB.update(
            {
                "process": child,
                "action": action,
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    log_event(
        "system.server_action",
        "Server control requested from the web page",
        action=action,
    )
    return no_store(jsonify({"ok": True, "action": action, "pid": child.pid})), 202


@index_bp.get("/api/update")
def update_state():
    """Report the installed build, the last run, the check result, and the log."""
    log_tail, log_truncated = update_log_tail()
    snapshot = update_job_snapshot()
    # The idle check writes its result to the same status file, so this view
    # answers "is there an update?" even when the page was closed at the time.
    return no_store(
        jsonify(
            {
                **update_build_info(),
                "script_available": update_script_ready(),
                **snapshot,
                "check": update_check_state(snapshot, log_tail),
                "auto": update_auto_state(),
                "log": log_tail,
                "log_truncated": log_truncated,
            }
        )
    )


@index_bp.post("/api/update/run")
def update_run():
    """Run update.sh for a dry-run check or a real update, detached from Flask."""
    body = request.get_json(silent=True) or {}
    mode = str(body.get("mode") or "apply").strip().lower()
    try:
        target = normalize_update_target(body.get("source"), body.get("value"))
        new_process = start_update_job(mode, target=target)
    except UpdateJobError as exc:
        # "busy" covers a job that is still running after a server restart, so
        # the same updater is never replaced by a second one.
        key, status = {
            "invalid_mode": ("update_mode_invalid", 400),
            "invalid_target": ("update_target_invalid", 400),
            "missing": ("update_script_missing", 400),
            "busy": ("update_busy", 409),
        }.get(exc.kind, ("update_start_failed", 500))
        return jsonify(
            {"ok": False, "error": status_message(request_language(), key)}
        ), status
    log_event(
        "system.update_started",
        "Started a system update from the web page",
        mode=mode,
        source=target["source"],
        target=target["value"],
    )
    return jsonify({"ok": True, "mode": mode, "pid": new_process.pid}), 202


TOOL_RESULT_CONTINUATION = (
    "The user approved the tool `{name}` and it has already run. Its output follows.\n\n"
    "{output}\n\n"
    "Continue the answer you were giving in plain text: do not greet the user again, do not ask "
    "what they need, and never show a tool_call or raw JSON unless it is the answer."
)


QUESTION_ANSWER_CONTINUATION = (
    "The user picked an answer to your ask_user question: {answer}\n\n"
    "Continue the task from it without asking the same thing again, and never show a "
    "tool_call or raw JSON unless it is the answer."
)


def prepare_tool_result_turns(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Wrap an approved tool result so the model continues instead of restarting.

    The page sends the tool output as a user turn after an approval, which read
    like a brand new question: the model greeted the user and began again. The
    turn keeps its content for the page and the history, but the provider sees a
    tool-result continuation instead.

    The placeholder turn that asked for the approval is dropped on the way: it
    is page text, and replaying it made a small model copy the sentence instead
    of answering from the tool result.
    """
    prepared: list[dict[str, Any]] = []
    for item in messages:
        if not isinstance(item, dict):
            continue
        if item.get("role") == "assistant" and is_approval_placeholder(
            item.get("content")
        ):
            continue
        if item.get("question_answer"):
            # The picked choice is a user turn for the page and the history, but
            # the provider must read it as the answer to its own question.
            # Encode as a JSON string literal so the answer is quoted, delimited
            # data: injected control text cannot read as a new instruction.
            answer_text = json.dumps(str(item.get("content") or ""), ensure_ascii=False)
            prepared.append(
                {
                    "role": item.get("role", "user"),
                    "content": QUESTION_ANSWER_CONTINUATION.format(answer=answer_text),
                }
            )
            continue
        if item.get("tool_result"):
            name = str(item.get("tool_name") or "a tool")[:60]
            prepared.append(
                {
                    "role": item.get("role", "user"),
                    "content": TOOL_RESULT_CONTINUATION.format(
                        name=name, output=str(item.get("content") or "")
                    ),
                }
            )
            continue
        prepared.append(item)
    return prepared


CONTEXT_MAX_MESSAGES = 5_000
CONTEXT_MAX_TEXT_CHARS = 4_000_000
CONTEXT_ROLES = {"user", "assistant", "system"}


def context_request_messages(raw: Any) -> list[dict[str, Any]]:
    """Validate and trim the message list a context request carries.

    Only the role, the text and the attachment metadata matter for token
    accounting and summarising, so inline base64 bytes are dropped here instead
    of being parsed again.
    """
    if not isinstance(raw, list) or len(raw) > CONTEXT_MAX_MESSAGES:
        raise ValueError("invalid message list")
    total_chars = 0
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("invalid message")
        role = str(item.get("role") or "user").strip().lower()
        if role not in CONTEXT_ROLES:
            role = "user"
        content = item.get("content")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise ValueError("invalid content")
        total_chars += len(content)
        if total_chars > CONTEXT_MAX_TEXT_CHARS:
            raise ValueError("context too large")
        message: dict[str, Any] = {"role": role, "content": content}
        attachment = item.get("attachment")
        if isinstance(attachment, dict) and attachment.get("name"):
            message["attachment"] = {
                "name": str(attachment["name"])[:200],
                "mime_type": str(attachment.get("mime_type") or "")[:100],
            }
        cleaned.append(message)
    return cleaned


@index_bp.post("/api/context")
def context_meter():
    """Report how much of the model's context window a conversation occupies."""
    body = request.get_json(silent=True) or {}
    language = normalize_language(body.get("lang"))
    try:
        messages = context_request_messages(body.get("messages"))
    except ValueError:
        return jsonify({"error": status_message(language, "context_invalid")}), 400
    settings = load_settings()
    provider = normalize_provider(
        body.get("provider") or settings.get("provider", "openai")
    )
    model = str(body.get("model") or settings.get("model") or "")
    report = context_report(messages, provider, model)
    report.update({"provider": provider, "model": model})
    return no_store(jsonify(report))


@index_bp.post("/api/chat/compact")
def chat_compact():
    """Summarise the older part of a conversation into one compact briefing.

    The page keeps the full transcript for reading and sends this briefing plus
    the newest messages to the provider, so compressing the context never
    deletes what the user wrote.
    """
    limited = rate_limit_response("chat")
    if limited:
        return limited
    body = request.get_json(silent=True) or {}
    language = normalize_language(body.get("lang"))
    # A send runs this before its chat request, so it carries the same turn id:
    # Stop ends the most expensive request of a send, not only the answer.
    turn_id = str(body.get("turn_id") or "").strip()[:100]
    if turn_id and _agent_turn_cancelled(turn_id):
        return _json_status(_cancelled_agent_payload(turn_id, language), 409)
    try:
        messages = context_request_messages(body.get("messages"))
    except ValueError:
        return jsonify({"error": status_message(language, "context_invalid")}), 400
    keep_recent = body.get("keep_recent")
    if not isinstance(keep_recent, int) or isinstance(keep_recent, bool):
        keep_recent = COMPACT_KEEP_RECENT
    keep_recent = max(0, min(keep_recent, 40))
    previous_summary = body.get("previous_summary")
    if not isinstance(previous_summary, str):
        previous_summary = ""
    previous_summary = previous_summary.strip()[:COMPACT_SUMMARY_MAX_CHARS]
    covered = max(0, len(messages) - keep_recent)
    if covered <= 0:
        return jsonify(
            {
                "summary": previous_summary,
                "covered": 0,
                "unchanged": True,
            }
        )
    transcript = compaction_transcript(messages[:covered], previous_summary)
    if not transcript.strip():
        return jsonify({"error": status_message(language, "compact_empty")}), 400
    settings = load_settings()
    requested_model = body.get("model")
    if isinstance(requested_model, str) and requested_model.strip():
        settings["model"] = requested_model.strip()
    # The briefing is a plain text task: no tools, no thinking budget, and a
    # small output cap so compression stays cheaper than the conversation.
    settings["system_prompt"] = COMPACT_SYSTEM_PROMPT
    settings["thinking_level"] = "off"
    settings["max_tokens"] = COMPACT_SUMMARY_MAX_TOKENS
    provider = normalize_provider(settings.get("provider"))
    request_secrets = secret_values()
    cancel_token = (
        PROVIDER_CANCEL.set(lambda: _agent_turn_cancelled(turn_id)) if turn_id else None
    )
    try:
        reply = call_provider_reply([{"role": "user", "content": transcript}], settings)
    except ProviderCancelled:
        log_event(
            "chat.compact_cancelled",
            "Stopped the compaction request with its turn",
            provider=provider,
            turn_id=turn_id,
        )
        return _json_status(_cancelled_agent_payload(turn_id, language), 409)
    except ProviderEmptyResponse:
        log_event(
            "chat.compact_failed", "The provider returned no summary", provider=provider
        )
        return jsonify({"error": status_message(language, "compact_empty")}), 502
    except requests.HTTPError as exc:
        detail = (
            exc.response.text
            if exc.response is not None
            else status_message(language, "chat_provider_error")
        )
        detail = redact_secrets(
            detail, api_key=safe_stored_api_key(provider, settings)
        )[:400]
        log_event(
            "chat.compact_failed",
            "The provider answered the compaction request with an error",
            provider=provider,
            status=exc.response.status_code if exc.response is not None else "unknown",
        )
        return jsonify(
            {"error": status_message(language, "compact_failed", detail=detail)}
        ), 502
    except PROVIDER_NETWORK_ERRORS as exc:
        status = 504 if isinstance(exc, requests.Timeout) else 502
        return error_response(
            language,
            "compact_failed",
            exc=exc,
            status=status,
            body={"compact_failed": True},
            event="chat.compact_failed",
            message="Could not reach the provider for compaction",
        )
    except (
        KeyError,
        IndexError,
        RuntimeError,
        ValueError,
        FileNotFoundError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        return error_response(
            language,
            "compact_failed",
            exc=exc,
            status=500,
            body={"compact_failed": True},
            event="chat.compact_failed",
            message="Could not compress the conversation context",
        )
    finally:
        if cancel_token is not None:
            PROVIDER_CANCEL.reset(cancel_token)
    summary = redact_command_output(reply.text.strip(), request_secrets)[
        :COMPACT_SUMMARY_MAX_CHARS
    ]
    if not summary:
        return jsonify({"error": status_message(language, "compact_empty")}), 502
    log_event(
        "chat.compacted",
        "Compressed the conversation context",
        provider=provider,
        model=settings.get("model"),
        covered=covered,
    )
    return jsonify(
        {
            "summary": summary,
            "covered": covered,
            "unchanged": False,
            "provider": provider,
            "model": settings.get("model"),
            "usage": reply.usage,
        }
    )


# ---------------------------------------------------------------------------
# Agent turn runtime
#
# One chat turn may run several tool-calling rounds. An agent turn can chain
# further rounds through /api/agent/continue, stream every tool result over
# Server-Sent Events, and be cancelled with /api/agent/cancel. The server keeps
# no conversation checkpoint: the page owns the transcript and posts it back,
# so a continuation can never rewrite a saved history file.
# ---------------------------------------------------------------------------

# A stored conversation id is a 36-character UUID.
HISTORY_ID_LENGTH = 36
AGENT_TURN_TTL_SECONDS = 3600
# A finished turn waits this long for the page to collect its answer, so a
# reload that outlives the request can still show the reply. It matches the
# running-turn TTL because the page keeps its own marker for the same hour: a
# shorter server TTL made a reload after 15 minutes ask for a dropped turn.
AGENT_TURN_RESULT_TTL_SECONDS = AGENT_TURN_TTL_SECONDS
ACTIVE_AGENT_TURNS: dict[str, dict[str, Any]] = {}
ACTIVE_AGENT_TURNS_LOCK = threading.Lock()
# Readers of a running turn wait for the next event instead of polling.
AGENT_TURN_CHANGED = threading.Condition(ACTIVE_AGENT_TURNS_LOCK)


def _prune_agent_turns(now: float) -> None:
    """Drop turns nothing has touched for their TTL (caller holds the lock)."""
    for key, item in list(ACTIVE_AGENT_TURNS.items()):
        ttl = (
            AGENT_TURN_RESULT_TTL_SECONDS
            if item.get("done")
            else AGENT_TURN_TTL_SECONDS
        )
        if now - float(item.get("seen_at", 0)) > ttl:
            ACTIVE_AGENT_TURNS.pop(key, None)


def _new_agent_turn_state(now: float) -> dict[str, Any]:
    return {
        "cancelled": False,
        "seen_at": now,
        "resumable": False,
        "conversation_id": "",
        "kind": "chat",
        "started_at": now,
        # A reload replays these before it follows the live turn.
        "events": [],
        # Rows for tools that ran before this turn, such as an approved call.
        "seed_steps": [],
        "final": None,
        "done": False,
    }


def _register_agent_turn(
    turn_id: str,
    *,
    resumable: bool = False,
    conversation_id: str = "",
    kind: str = "chat",
) -> None:
    """Mark a turn as running, keeping a cancel flag set before it started."""
    now = time.time()
    with AGENT_TURN_CHANGED:
        _prune_agent_turns(now)
        state = ACTIVE_AGENT_TURNS.setdefault(turn_id, _new_agent_turn_state(now))
        state["seen_at"] = now
        if resumable:
            # A streaming turn outlives the request that started it: keep its
            # events and final answer so a reload can attach again.
            state["resumable"] = True
            state["conversation_id"] = conversation_id[:HISTORY_ID_LENGTH]
            state["kind"] = "agent" if kind == "agent" else "chat"
            state["started_at"] = now
        AGENT_TURN_CHANGED.notify_all()
    # Every open page learns that work started, so it can say so and refuse to
    # send a second turn into the same conversation.
    live.publish("turns")


def _finish_agent_turn(turn_id: str) -> None:
    """Forget a one-shot turn; keep a resumable or cancelled turn for its TTL."""
    with AGENT_TURN_CHANGED:
        state = ACTIVE_AGENT_TURNS.get(turn_id)
        if state is None:
            return
        state["seen_at"] = time.time()
        if state.get("resumable") or state.get("cancelled"):
            live.publish("turns")
            return
        ACTIVE_AGENT_TURNS.pop(turn_id, None)
    live.publish("turns")


def _publish_agent_event(turn_id: str, name: str, data: Any) -> None:
    """Buffer one stream event for every reader, present and future."""
    with AGENT_TURN_CHANGED:
        state = ACTIVE_AGENT_TURNS.get(turn_id)
        if state is None or state.get("done"):
            return
        state["events"].append((name, data))
        state["seen_at"] = time.time()
        AGENT_TURN_CHANGED.notify_all()


def _step_output(result: dict[str, Any]) -> str:
    """One short text from a tool result, for the expandable row."""
    parts = []
    for key in ("stdout", "stderr", "content", "error", "message"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    text = "\n".join(parts)
    return text[:1200] + ("…" if len(text) > 1200 else "")


def _tool_result_step(message: Any) -> dict[str, Any] | None:
    """The row for a tool the page ran after approval.

    That call happened in the previous turn, so this turn has no tool_start
    event; the result message is the only record of it.
    """
    if not isinstance(message, dict) or not message.get("tool_result"):
        return None
    content = str(message.get("content") or "")
    _, _, body = content.partition("\n")
    try:
        result = json.loads(body) if body.strip() else {}
    except ValueError:
        result = {}
    if not isinstance(result, dict):
        result = {}
    try:
        duration_ms = max(0, int(float(result.get("duration_ms") or 0)))
    except (TypeError, ValueError):
        duration_ms = 0
    tool = str(message.get("tool_name") or result.get("tool") or "").strip()
    if not tool:
        # A row with no tool name would read as an empty line on the answer.
        return None
    step: dict[str, Any] = {
        "tool": tool,
        "detail": str(result.get("command") or result.get("path") or "")[:200],
        "duration_ms": duration_ms,
        "ok": bool(result.get("ok", True)),
    }
    error = result.get("error")
    if isinstance(error, str) and error:
        step["error"] = error[:300]
    output = _step_output(result)
    if output:
        step["output"] = output
    return step


def _steps_from_events(events: list[tuple[str, Any]]) -> list[dict[str, Any]]:
    """Pair a turn's buffered tool events into the rows its answer keeps.

    The page can collect the same rows from the stream, but a turn that ran
    while no page was attached has no reader: the final payload carries them so
    every client saves the same transcript.
    """
    steps: list[dict[str, Any]] = []
    starts: dict[str, dict[str, Any]] = {}
    for name, data in events:
        if not isinstance(data, dict):
            continue
        key = f"{data.get('round', 0)}:{data.get('index', 0)}"
        if name == "tool_start":
            starts[key] = {
                "tool": str(data.get("tool") or ""),
                "detail": str(data.get("detail") or "")[:200],
            }
            continue
        if name != "tool_result":
            continue
        start = starts.pop(key, {})
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        step: dict[str, Any] = {
            "tool": str(data.get("tool") or start.get("tool") or ""),
            "detail": str(data.get("detail") or start.get("detail") or "")[:200],
            "duration_ms": max(0, int(data.get("duration_ms") or 0)),
            "ok": bool(data.get("ok", True)),
        }
        error = result.get("error")
        if isinstance(error, str) and error:
            step["error"] = error[:300]
        output = _step_output(result)
        if output:
            step["output"] = output
        steps.append(step)
        if len(steps) >= 50:
            break
    return steps


def _publish_agent_final(turn_id: str, payload: dict[str, Any], status: int) -> None:
    """Store the end of a turn so a reload can still collect it."""
    with AGENT_TURN_CHANGED:
        state = ACTIVE_AGENT_TURNS.get(turn_id)
        if state is None:
            return
        if isinstance(payload, dict) and "steps" not in payload:
            steps = list(state.get("seed_steps") or []) + _steps_from_events(
                state["events"]
            )
            if steps:
                payload["steps"] = steps[:50]
        state["final"] = {"payload": payload, "status": status}
        state["done"] = True
        state["seen_at"] = time.time()
        AGENT_TURN_CHANGED.notify_all()


def _cancel_agent_turn(turn_id: str) -> None:
    """Flag a turn for cancellation, even if its request has not started yet."""
    now = time.time()
    with ACTIVE_AGENT_TURNS_LOCK:
        _prune_agent_turns(now)
        # A cancel can arrive before the request-registering the turn, so the
        # state must already have the shape a stream reader expects.
        state = ACTIVE_AGENT_TURNS.setdefault(turn_id, _new_agent_turn_state(now))
        state["cancelled"] = True
        state["seen_at"] = now


def _agent_turn_cancelled(turn_id: str) -> bool:
    """Whether the page asked to cancel this turn."""
    with ACTIVE_AGENT_TURNS_LOCK:
        state = ACTIVE_AGENT_TURNS.get(turn_id)
        return bool(state and state.get("cancelled"))


def _cancelled_agent_payload(turn_id: str, language: str) -> dict[str, Any]:
    return {
        "cancelled": True,
        "turn_id": turn_id,
        "error": status_message(language, "agent_cancelled"),
    }


def _ignore_agent_event(_event: str, _data: dict[str, Any]) -> None:
    """Default event sink for a turn that answers with one JSON body."""


def _assign_tool_call_ids(tool_requests: list[dict[str, Any]]) -> None:
    """Give every call a non-empty id, unique within the turn."""
    used_ids = {str(tc.get("id")) for tc in tool_requests if tc.get("id")}
    counter = 0
    for tool_request in tool_requests:
        if tool_request.get("id"):
            continue
        new_id = f"call_{counter}"
        while new_id in used_ids:
            counter += 1
            new_id = f"call_{counter}"
        tool_request["id"] = new_id
        used_ids.add(new_id)
        counter += 1


@dataclass
class _AgentContext:
    """Everything a tool round needs from its turn.

    Grouping these keeps the batch runner from taking a dozen arguments, and the
    provider/model fields are updated when a fallback answers instead.
    """

    turn_id: str
    settings: dict[str, Any]
    command_mode: str
    provider: str
    model: str
    request_secrets: list[str]
    reasoning_parts: list[str]
    started_at: float
    emit: Any


def _assistant_tool_message(
    answer: str,
    tool_requests: list[dict[str, Any]],
    reply: ProviderReply,
) -> dict[str, Any]:
    """Build the assistant turn that carries tool calls (and signed replay data)."""
    message: dict[str, Any] = {"role": "assistant", "content": answer}
    if tool_requests:
        message["tool_calls"] = [
            {"id": tc.get("id", ""), "name": tc["name"], "arguments": tc["arguments"]}
            for tc in tool_requests
        ]
    if reply.thinking_blocks:
        message["thinking_blocks"] = reply.thinking_blocks
    if reply.signed_parts:
        message["signed_parts"] = reply.signed_parts
    return message


def _tool_call_detail(tool_request: dict[str, Any], secrets_found: list[str]) -> str:
    """Name what a tool call works on, in one short and secret-free line.

    The live status card shows the tool name and this line, so a command shows
    the command itself and a file tool shows its path. The turn's own secret
    list does the redaction, so this reads no settings per tool call.
    """
    arguments = tool_request.get("arguments")
    if not isinstance(arguments, dict):
        return ""
    if str(tool_request.get("name") or "").startswith("mcp__"):
        try:
            joined = json.dumps(arguments, ensure_ascii=False)
        except (TypeError, ValueError):
            joined = ""
        if joined:
            return redact_command_output(joined, secrets_found)[:200]
        return ""
    detail = ""
    for key in ("command", "path", "name"):
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            detail = " ".join(value.split())
            if key == "command":
                # A clone URL can carry a token in its userinfo part.
                detail = mask_url_credentials(
                    redact_command_output(detail, secrets_found)
                )
            break
    return detail[:200]


def _execute_tool_batch(
    context: _AgentContext,
    tool_requests: list[dict[str, Any]],
    *,
    usage: dict[str, Any] | None,
    round_index: int,
) -> tuple[str, Any]:
    """Run one round's tool calls.

    Returns ``("halt", (payload, status))`` when the turn must stop for an
    approval or a cancellation, or ``("done", [tool result messages])`` when the
    calls ran. Each finished call is reported through ``emit`` (SSE) and logged
    with the turn id, round, call id and duration so a chain is traceable.
    """
    if usage:
        # The page shows the tokens this turn has spent so far while it works.
        context.emit("usage", {"turn_id": context.turn_id, "usage": usage})
    gated_call = _gated_tool_call(tool_requests, context.settings, context.command_mode)
    if gated_call is not None:
        return "halt", (
            _approval_response(
                gated_call,
                provider=context.provider,
                model=context.model,
                usage=usage,
                reasoning_parts=context.reasoning_parts,
                request_secrets=context.request_secrets,
                started_at=context.started_at,
                turn_id=context.turn_id,
            ),
            200,
        )
    _assign_tool_call_ids(tool_requests)
    # A gated call returned above, so auto mode is the only mode that reaches
    # this point with approval to run the batch.
    approved = context.command_mode == "auto"
    tool_messages: list[dict[str, Any]] = []
    for index, tool_request in enumerate(tool_requests, start=1):
        if _agent_turn_cancelled(context.turn_id):
            return "halt", (
                _cancelled_agent_payload(context.turn_id, request_language()),
                409,
            )
        detail = _tool_call_detail(tool_request, context.request_secrets)
        context.emit(
            "tool_start",
            {
                "turn_id": context.turn_id,
                "round": round_index,
                "index": index,
                "call_id": tool_request["id"],
                "tool": tool_request["name"],
                "detail": detail,
            },
        )
        call_started = time.perf_counter()
        # run_command polls this so Stop kills the child group immediately.
        cancel_token = TOOL_CANCEL.set(lambda: _agent_turn_cancelled(context.turn_id))
        try:
            result = run_local_tool(
                tool_request["name"],
                tool_request["arguments"],
                approved=approved,
            )
        except Exception as exc:
            # Keep the exception detail in the log: this result is emitted to
            # the page and sent back to the model, so it must stay a fixed
            # localized message rather than exception text.
            result = tool_error(
                tool_request["name"],
                status_message(request_language(), "tool_failed"),
            )
            log_event(
                "tool.failed",
                f"Tool {tool_request['name']} failed",
                tool=tool_request["name"],
                error=redact_secrets(str(exc))[:300],
            )
        finally:
            TOOL_CANCEL.reset(cancel_token)
        if _agent_turn_cancelled(context.turn_id):
            log_event(
                "agent.cancelled",
                "Stopped after a tool call was cancelled",
                turn_id=context.turn_id,
                tool=tool_request["name"],
            )
            return "halt", (
                _cancelled_agent_payload(context.turn_id, request_language()),
                409,
            )
        duration_ms = round((time.perf_counter() - call_started) * 1000)
        log_event(
            "tool.call",
            f"Finished {tool_request['name']}",
            turn_id=context.turn_id,
            parent="chat",
            round=round_index,
            index=index,
            call_id=tool_request["id"],
            tool=tool_request["name"],
            duration_ms=duration_ms,
            ok=bool(result.get("ok", True)),
        )
        context.emit(
            "tool_result",
            {
                "turn_id": context.turn_id,
                "round": round_index,
                "index": index,
                "call_id": tool_request["id"],
                "tool": tool_request["name"],
                "detail": detail,
                "ok": bool(result.get("ok", True)),
                "duration_ms": duration_ms,
                "result": result,
            },
        )
        tool_messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_request["id"],
                "tool_call_name": tool_request["name"],
                "content": json.dumps(result, ensure_ascii=False),
            }
        )
    return "done", tool_messages


def _continuation_messages(raw: Any) -> list[dict[str, Any]]:
    """Validate the transcript a continuation posts back.

    The page owns the conversation, so the body can carry tool calls, tool
    results and signed replay parts. Only the known keys are kept, and the size
    is bounded so one request cannot grow without limit.
    """
    if not isinstance(raw, list) or not raw or len(raw) > AGENT_CONTINUE_MAX_MESSAGES:
        raise ValueError("invalid message list")
    total_chars = 0
    messages: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("invalid message")
        role = str(item.get("role") or "").strip().lower()
        if role not in {"user", "assistant", "system", "tool"}:
            raise ValueError("invalid role")
        content = item.get("content")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise ValueError("invalid content")
        total_chars += len(content)
        if total_chars > AGENT_CONTINUE_MAX_CHARS:
            raise ValueError("continuation too large")
        message: dict[str, Any] = {"role": role, "content": content}
        tool_calls = item.get("tool_calls")
        if isinstance(tool_calls, list):
            calls = []
            for call in tool_calls[:32]:
                if not isinstance(call, dict):
                    continue
                name = str(call.get("name") or "").strip()[:100]
                arguments = call.get("arguments")
                if not name or not isinstance(arguments, dict):
                    continue
                calls.append(
                    {
                        "id": str(call.get("id") or "")[:100],
                        "name": name,
                        "arguments": arguments,
                    }
                )
            if calls:
                message["tool_calls"] = calls
        for key in ("tool_call_id", "tool_call_name"):
            value = item.get(key)
            if isinstance(value, str) and value:
                message[key] = value[:200]
        for key in ("thinking_blocks", "signed_parts"):
            value = item.get(key)
            if isinstance(value, list):
                message[key] = value[:64]
        attachment = item.get("attachment")
        if isinstance(attachment, dict) and attachment.get("name"):
            message["attachment"] = {
                "name": str(attachment["name"])[:200],
                "mime_type": str(attachment.get("mime_type") or "")[:100],
            }
            data = attachment.get("data")
            if isinstance(data, str):
                message["attachment"]["data"] = data
        messages.append(message)
    return messages


def _pending_tool_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the assistant turn's pending tool calls, if it ends the transcript."""
    if not messages:
        return []
    last = messages[-1]
    if not isinstance(last, dict) or last.get("role") != "assistant":
        return []
    raw = last.get("tool_calls")
    if not isinstance(raw, list) or not raw:
        return []
    requests: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            return []
        name = str(item.get("name") or "").strip()
        arguments = item.get("arguments")
        if not name or not isinstance(arguments, dict):
            return []
        requests.append(
            {
                "id": str(item.get("id") or ""),
                "name": name,
                "arguments": arguments,
            }
        )
    return requests


def _latest_user_text(messages: list[dict[str, Any]]) -> str:
    """Return the newest user message text of a transcript, or an empty string."""
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return " ".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
    return ""


def _run_agent_turn(
    body: dict[str, Any],
    emit: Any = None,
    continuation: bool = False,
) -> tuple[dict[str, Any], int]:
    """Answer one chat turn, running its tool rounds.

    ``continuation`` resumes a transcript that already ends with the assistant
    turn's pending tool calls: those calls run first, then the model answers.
    """
    emit = emit or _ignore_agent_event
    turn_id = str(body.get("turn_id") or "").strip()[:100] or uuid.uuid4().hex
    _register_agent_turn(turn_id)
    language = request_language()
    try:
        if _agent_turn_cancelled(turn_id):
            return _cancelled_agent_payload(turn_id, language), 409
        raw_messages = body.get("messages")
        if continuation:
            try:
                messages = _continuation_messages(raw_messages)
            except ValueError:
                return {
                    "error": status_message(language, "agent_continue_invalid"),
                    "turn_id": turn_id,
                }, 400
        else:
            messages = raw_messages
            if not messages or not isinstance(messages, list):
                return {"error": status_message(language, "chat_message_required")}, 400

        # An approved tool ran in the previous turn, so this turn has no
        # tool_start event for it; keep its row on the answer that follows.
        seed_step = _tool_result_step(messages[-1]) if messages else None
        if seed_step:
            with AGENT_TURN_CHANGED:
                state = ACTIVE_AGENT_TURNS.get(turn_id)
                if state is not None:
                    state["seed_steps"] = [seed_step]

        provider = "openai"
        # Bound before the try block: the error handlers below must never raise
        # a NameError that hides the real cause.
        settings: dict[str, Any] = {}
        try:
            log_event(
                "chat.start",
                "Started processing a message",
                message_count=len(messages),
                turn_id=turn_id,
                continuation=continuation,
            )
            settings = load_settings()
            provider = str(settings.get("provider", "openai")).lower()
            request_skills = body.get("skills")
            if isinstance(request_skills, list):
                # Slash commands can apply a skill to one turn without changing
                # the skills saved in Settings.
                available_skills = {item["name"] for item in list_skills()}
                settings["skills"] = list(
                    dict.fromkeys(
                        name
                        for name in map(str, request_skills)
                        if name in available_skills
                    )
                )
            requested_thinking = body.get("thinking_level")
            if requested_thinking in {"off", "low", "medium", "high"}:
                settings["thinking_level"] = requested_thinking
            requested_model = body.get("model")
            if isinstance(requested_model, str) and requested_model.strip():
                settings["model"] = requested_model.strip()
            command_mode = normalize_command_mode(
                body.get("command_mode", settings.get("command_mode", "manual"))
            )
            # The chat page sends true only in work mode; there is no saved
            # switch behind it.
            agent_mode = parse_bool(body.get("agent_mode", False), False)
            # A temporary chat never writes a record, so the page hides the
            # handoff button there and the prompt must not point at it.
            temporary = parse_bool(body.get("temporary", False), False)
            # Native function-calling schemas for the provider. Only the work
            # mode gets them: plain chat can talk and attach files, but it may
            # never invoke a tool or change data.
            tool_schemas = tool_definitions() if agent_mode else []
            settings["system_prompt"] = build_system_prompt(
                settings,
                messages,
                tools_enabled=agent_mode,
                temporary=temporary,
            )
            provider = str(settings.get("provider", "openai")).lower()
            if not continuation:
                # Must run before clean_messages(), which keeps only role and
                # content for a normal turn.
                messages = prepare_tool_result_turns(messages)
            messages = clean_messages(messages, settings)
            # Messages added from here on are what a continuation sends back:
            # the page already owns the earlier transcript (including any
            # attachment bytes), so echoing the whole thing would duplicate them.
            turn_start = len(messages)
            unsupported = None
            if normalize_provider(provider) in {"openai", "hf", "or", "groq"}:
                unsupported = next(
                    (
                        item["attachment"]
                        for item in messages
                        if isinstance(item.get("attachment"), dict)
                        and not str(
                            item["attachment"].get("mime_type") or ""
                        ).startswith("image/")
                    ),
                    None,
                )
            if unsupported:
                return {
                    "error": status_message(
                        normalize_language(body.get("lang")),
                        "attachment_unsupported",
                        name=unsupported.get("name", ""),
                        mime=unsupported.get("mime_type", ""),
                    ),
                    "turn_id": turn_id,
                }, 400
            started_at = time.perf_counter()
            fallback_used = None
            # Capture secret values once before any provider call so the same
            # snapshot redacts reasoning, tool output, and the final answer.
            request_secrets = secret_values()
            # Every provider call in this turn contributes its thinking text, so
            # a tool round-trip shows the whole reasoning, not only the last one.
            reasoning_parts: list[str] = []

            def ask_provider(active_settings: dict[str, Any]) -> ProviderReply:
                # Same turn id for the provider request: Stop can close a call
                # that is still waiting for the model, not only the next round.
                cancel_token = PROVIDER_CANCEL.set(
                    lambda: _agent_turn_cancelled(turn_id)
                )
                call_started = time.perf_counter()
                try:
                    reply = call_provider_reply(
                        messages, active_settings, tools=tool_schemas
                    )
                finally:
                    PROVIDER_CANCEL.reset(cancel_token)
                if reply.reasoning:
                    reasoning_parts.append(reply.reasoning)
                # The card shows this wait as its own row, so a slow turn says
                # whether the model or a tool took the time.
                emit(
                    "thinking",
                    {
                        "turn_id": turn_id,
                        "duration_ms": round(
                            (time.perf_counter() - call_started) * 1000
                        ),
                    },
                )
                return reply

            def stop_for_cancel() -> tuple[dict[str, Any], int] | None:
                if not _agent_turn_cancelled(turn_id):
                    return None
                log_event(
                    "agent.cancelled",
                    "Stopped an agent turn on request",
                    turn_id=turn_id,
                )
                return _cancelled_agent_payload(turn_id, language), 409

            context = _AgentContext(
                turn_id=turn_id,
                settings=settings,
                command_mode=command_mode,
                provider=provider,
                model=str(settings.get("model") or ""),
                request_secrets=request_secrets,
                reasoning_parts=reasoning_parts,
                started_at=started_at,
                emit=emit,
            )

            # A continuation starts with the previous reply's pending calls: run
            # them before asking the model for the next step.
            if continuation and agent_mode:
                pending = _pending_tool_calls(messages)
                if pending:
                    outcome, value = _execute_tool_batch(
                        context, pending, usage=None, round_index=1
                    )
                    if outcome == "halt":
                        return value
                    messages.extend(value)

            cancelled = stop_for_cancel()
            if cancelled:
                return cancelled
            try:
                reply = ask_provider(settings)
                answer = reply.text
                usage = reply.usage
            except requests.HTTPError as primary_error:
                fallback_provider = normalize_provider(
                    settings.get("fallback_provider")
                )
                fallback_model = str(settings.get("fallback_model") or "").strip()
                primary_provider = normalize_provider(settings.get("provider"))
                status_code = (
                    primary_error.response.status_code
                    if primary_error.response is not None
                    else None
                )
                same_target = (
                    fallback_provider == primary_provider
                    and fallback_model == settings["model"]
                )
                can_fallback = (
                    bool(settings.get("fallback_enabled"))
                    and fallback_model
                    and not same_target
                    and status_code in {400, 404, 429, 500, 502, 503, 504}
                )
                if not can_fallback:
                    raise
                if fallback_provider != primary_provider:
                    settings["base_url"] = ""
                settings["provider"] = fallback_provider
                settings["model"] = fallback_model
                # Report the provider that actually answered the turn.
                provider = fallback_provider
                context.provider = fallback_provider
                context.model = str(settings["model"])
                reply = ask_provider(settings)
                answer = reply.text
                usage = reply.usage
                fallback_used = fallback_model

            # Only a turn that asks for work must say where the work continues.
            # A plain question keeps its explanation, and so keeps no question.
            work_requested = requests_work(_latest_user_text(messages))
            # After the user turns the offer down, the next turn is a normal
            # chat: a repeated work-mode mention must not bring the card back.
            work_declined = declines_work(_latest_user_text(messages))
            repaired = False
            for round_index in range(1, AGENT_MAX_ROUNDS + 1):
                cancelled = stop_for_cancel()
                if cancelled:
                    return cancelled
                # Native function calls come from reply.tool_calls (set by the
                # provider). If the provider doesn't support structured tool
                # calls, tool_calls is None and we fall through to the text-based
                # <tool_call> parsing below for backward compatibility.
                tool_requests = reply.tool_calls or []
                if not agent_mode:
                    # Plain chat keeps the answer and ignores any tool request:
                    # no parsing, no approval, no execution. The text is still
                    # checked: a model without tools can claim it saved a file
                    # or name a shortcut the page does not have.
                    issues = answer_issues(answer, temporary=temporary)
                    if (
                        not issues
                        and work_requested
                        and not has_next_step(answer, temporary=temporary)
                    ):
                        # The answer accepted the task and never said where it
                        # continues, so no question would appear under it.
                        issues = ["missing_next_step"]
                    if issues:
                        log_event(
                            "chat.guard_repair_requested",
                            "Asked the model to rewrite a chat answer",
                            issues=",".join(issues),
                            turn_id=turn_id,
                        )
                        messages.extend(
                            [
                                {"role": "assistant", "content": answer},
                                {
                                    "role": "user",
                                    "content": chat_answer_repair_instruction(
                                        temporary=temporary
                                    ),
                                },
                            ]
                        )
                        reply = ask_provider(settings)
                        answer = reply.text
                        usage = reply.usage
                        issues = answer_issues(answer, temporary=temporary)
                        if not issues and not has_next_step(
                            answer, temporary=temporary
                        ):
                            # The rewrite answered nothing ("สร้างไฟล์") or
                            # dropped the next step entirely.
                            issues = ["missing_next_step"]
                    if issues:
                        log_event(
                            "chat.guard_fallback",
                            "Replaced a chat answer that still broke the chat rules",
                            issues=",".join(issues),
                            turn_id=turn_id,
                        )
                        answer = safe_chat_answer(language, temporary=temporary)
                    break
                if not tool_requests and has_tool_marker(answer):
                    # Text-based protocol fallback: a model that doesn't support
                    # native function calling may still emit <tool_call> blocks.
                    # Parse whenever no native calls are present (even after a
                    # repair) so valid text calls in a repair reply still run;
                    # ``repaired`` only limits issuing another repair request.
                    try:
                        tool_requests = parse_tool_requests(answer)
                    except ValueError as exc:
                        log_event(
                            "tool.parse_failed",
                            "Skipped an unreadable tool_call",
                            error=str(exc),
                        )
                        tool_requests = []
                    if not tool_requests and not repaired:
                        repaired = True
                        log_event(
                            "tool.repair_requested",
                            "Asked the model to resend an unreadable tool_call",
                        )
                        messages.extend(
                            [
                                {"role": "assistant", "content": answer},
                                {
                                    "role": "user",
                                    "content": TOOL_CALL_REPAIR_INSTRUCTION,
                                },
                            ]
                        )
                        reply = ask_provider(settings)
                        answer = reply.text
                        usage = reply.usage
                        continue
                if not tool_requests:
                    break
                # ask_user is not a tool that runs on the server: it pauses the
                # turn and hands the question to the page, which shows the
                # choices. The pick comes back as a question_answer turn and the
                # model continues from it, in auto mode as well.
                question_request = next(
                    (
                        item
                        for item in tool_requests
                        if TOOL_ALIASES.get(item["name"], item["name"]) == "ask_user"
                    ),
                    None,
                )
                if question_request is not None:
                    try:
                        question = normalize_question_request(
                            question_request.get("arguments")
                        )
                    except ValueError as exc:
                        log_event(
                            "tool.question_invalid",
                            "Skipped an unreadable ask_user call",
                            error=str(exc),
                        )
                        question = None
                    tool_requests = [
                        item for item in tool_requests if item is not question_request
                    ]
                    if question is not None:
                        # The bubble is the question itself; choices render under it.
                        return {
                            "answer": redact_command_output(
                                question["question"], request_secrets
                            ),
                            "provider": provider,
                            "question_request": question,
                            "duration_ms": round(
                                (time.perf_counter() - started_at) * 1000
                            ),
                            "usage": usage,
                            "reasoning": redact_command_output(
                                "\n\n".join(reasoning_parts), request_secrets
                            ),
                            "model": settings["model"],
                            "turn_id": turn_id,
                        }, 200
                    if not tool_requests:
                        break
                outcome, value = _execute_tool_batch(
                    context, tool_requests, usage=usage, round_index=round_index
                )
                if outcome == "halt":
                    return value
                # Append the assistant turn with its native tool_calls, then one
                # tool result message per call. clean_messages() preserves
                # tool_calls and tool_call_id so they reach the provider. Signed
                # replay data (Anthropic thinking blocks, Gemini signed parts)
                # rides along so the continuation reconstructs the model turn.
                messages.extend(
                    [_assistant_tool_message(answer, tool_requests, reply)] + value
                )
                cancelled = stop_for_cancel()
                if cancelled:
                    return cancelled
                reply = ask_provider(settings)
                answer = reply.text
                usage = reply.usage

            # The round cap ended the turn while the model still wanted tools.
            # Plain chat ignores any tool call the model still emits, so only a
            # work-mode turn can run out of tool-call turns.
            if agent_mode and reply.tool_calls:
                log_event(
                    "tool.budget_exhausted",
                    "Tool-call budget exhausted with calls still pending",
                    provider=provider,
                    turn_id=turn_id,
                    agent_mode=agent_mode,
                )
                # Hand the pending turn back to the page, which resumes it
                # through /api/agent/continue. All applied tool effects are
                # already in the transcript, so nothing is replayed.
                messages = list(messages) + [
                    _assistant_tool_message(answer, reply.tool_calls, reply)
                ]
                return {
                    "answer": redact_command_output(answer, request_secrets),
                    "continue_needed": True,
                    "turn_id": turn_id,
                    # Only this turn's new turns: the page appends them to
                    # its own transcript, so attachment bytes are never
                    # echoed back and the payload stays small.
                    "new_messages": messages[turn_start:],
                    "provider": provider,
                    "model": settings["model"],
                    "usage": usage,
                    "reasoning": redact_command_output(
                        "\n\n".join(reasoning_parts), request_secrets
                    ),
                    "duration_ms": round((time.perf_counter() - started_at) * 1000),
                    "fallback_used": fallback_used,
                }, 202
            if has_tool_marker(answer):
                # Nothing usable came out of the tool protocol in this turn:
                # never show the raw block (it carries a command and can carry a
                # key). Text around the block is still delivered; a reply that
                # was only the unreadable call becomes a clear reason instead.
                answer = strip_tool_markers(answer)
                if not answer:
                    log_event(
                        "tool.unreadable",
                        "The final answer was only an unreadable tool_call",
                        provider=provider,
                        turn_id=turn_id,
                    )
                    return {
                        "error": status_message(language, "tool_call_unreadable"),
                        "turn_id": turn_id,
                    }, 502
            # A provider can stop before the reply is complete (token budget, a
            # safety or recitation block). The partial text is still delivered,
            # but it must never look like a finished answer.
            finish_reason = str((usage or {}).get("finish_reason") or "").strip()
            if finish_reason.upper() in CUT_FINISH_REASONS:
                log_event(
                    "chat.reply_cut",
                    "The provider stopped the reply early",
                    provider=provider,
                    reason=finish_reason,
                )
                answer = f"{answer}\n\n{status_message(language, 'chat_reply_cut', reason=finish_reason)}"
            # The page asks whether to continue in work mode when the answer
            # points at the handoff. Only plain chat offers it: a temporary chat
            # offers no handoff, and work mode is already there. A turn that
            # declined the offer never shows it again.
            work_offer = bool(
                not agent_mode
                and not temporary
                and not work_declined
                and mentions_work_mode(answer)
            )
            duration_ms = round((time.perf_counter() - started_at) * 1000)
            log_event(
                "chat.success",
                "Replied successfully",
                provider=provider,
                model=settings["model"],
                duration_ms=duration_ms,
                turn_id=turn_id,
            )
            # The model can echo a key it was given (a skill that embeds one, for
            # example), so what reaches the page - and the saved history - is
            # redacted here as well as in tool output.
            return {
                "answer": redact_command_output(answer, request_secrets),
                "reasoning": redact_command_output(
                    "\n\n".join(reasoning_parts), request_secrets
                ),
                "provider": provider,
                "model": settings["model"],
                "fallback_used": fallback_used,
                "duration_ms": duration_ms,
                "usage": usage,
                "work_offer": work_offer,
                "turn_id": turn_id,
            }, 200
        except requests.HTTPError as exc:
            api_key = safe_stored_api_key(provider, settings)
            # The provider body can carry request ids, URLs and key fragments,
            # so it goes to the log only; the response stays a fixed message.
            log_event(
                "provider.error",
                "The provider answered with an HTTP error",
                status=exc.response.status_code
                if exc.response is not None
                else "unknown",
                error=redact_secrets(
                    exc.response.text if exc.response is not None else "",
                    api_key=api_key,
                )[:300],
            )
            if exc.response is not None and exc.response.status_code in {429, 503}:
                provider_label = PROVIDER_LABELS.get(provider, "The provider")
                return {
                    "error": status_message(
                        language, "chat_busy", label=provider_label
                    ),
                    "turn_id": turn_id,
                }, 503
            return {
                "error": status_message(language, "chat_provider_error"),
                "turn_id": turn_id,
            }, 502
        except PROVIDER_NETWORK_ERRORS as exc:
            # requests timeouts and connection failures are OSError subclasses,
            # so they must be reported here before the generic handler turns
            # them into "could not process the message".
            log_event(
                "provider.network_error",
                "Could not reach the provider",
                provider=provider,
                error=redact_secrets(str(exc))[:300],
            )
            status = 504 if isinstance(exc, requests.Timeout) else 502
            return {
                "error": status_message(
                    language,
                    "chat_network_failed",
                    label=PROVIDER_LABELS.get(provider, provider),
                ),
                "turn_id": turn_id,
            }, status
        except ProviderCancelled:
            log_event(
                "agent.cancelled",
                "Closed the provider request on request",
                provider=provider,
                turn_id=turn_id,
            )
            return _cancelled_agent_payload(turn_id, language), 409
        except ProviderEmptyResponse as exc:
            log_event(
                "provider.empty_response",
                "The provider returned no text",
                provider=provider,
                reason=exc.finish_reason,
            )
            raw_reason = str(exc.finish_reason or "").strip().upper()
            reason = next(
                (
                    known
                    for known in (
                        "STOP",
                        "LENGTH",
                        "MAX_TOKENS",
                        "SAFETY",
                        "RECITATION",
                        "BLOCKLIST",
                        "PROHIBITED_CONTENT",
                        "SPII",
                        "OTHER",
                    )
                    if known == raw_reason
                ),
                "unknown",
            )
            return {
                "error": status_message(
                    language,
                    "chat_empty_response",
                    label=PROVIDER_LABELS.get(provider, provider),
                    reason=reason,
                ),
                "turn_id": turn_id,
            }, 502
        except (
            KeyError,
            IndexError,
            RuntimeError,
            ValueError,
            FileNotFoundError,
            OSError,
            subprocess.SubprocessError,
        ) as exc:
            log_event(
                "chat.error",
                "Could not process the message",
                error=str(exc),
                turn_id=turn_id,
            )
            return {
                "error": status_message(language, "chat_failed"),
                "turn_id": turn_id,
            }, 500
    finally:
        _finish_agent_turn(turn_id)


def _wants_stream(body: dict[str, Any]) -> bool:
    return body.get("stream") is True


# One stream can end while the turn still has rounds to run; the worker keeps
# going and the page can attach again after a reload.
MAX_STREAM_CONTINUATIONS = 6


def _turn_event_response(turn_id: str, after: int = 0) -> Response:
    """Stream a turn's buffered events, then follow it live until it finishes.

    The same reader serves the request that started the turn and a page that
    reattached after a reload, so buffered events are replayed from *after* and
    every listener can reach the final answer.
    """

    def generate():
        position = max(0, after)
        # An immediate comment flushes the headers through a reverse proxy.
        yield ": connected\n\n"
        while True:
            with AGENT_TURN_CHANGED:
                state = ACTIVE_AGENT_TURNS.get(turn_id)
                if state is None:
                    return
                pending = state["events"][position:]
                final = state.get("final")
                if not pending and final is None:
                    AGENT_TURN_CHANGED.wait(timeout=15)
                    state = ACTIVE_AGENT_TURNS.get(turn_id)
                    if state is None:
                        return
                    pending = state["events"][position:]
                    final = state.get("final")
                # Copy under the lock; a slow client must not block the worker.
                position += len(pending)
            for name, data in pending:
                yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            if final is not None:
                yield (
                    f"event: final\ndata: {json.dumps(final, ensure_ascii=False)}\n\n"
                )
                return
            if not pending:
                # Keep the connection alive while the model or a tool works.
                yield ": still working\n\n"

    response = Response(stream_with_context(generate()), mimetype="text/event-stream")
    response.headers["Cache-Control"] = "no-store"
    # A reverse proxy must not buffer the stream, or tool results arrive at the
    # end and streaming has no effect.
    response.headers["X-Accel-Buffering"] = "no"
    return response


def _stream_agent_response(
    body: dict[str, Any],
    continuation: bool = False,
) -> Response:
    """Run one turn on a worker thread and stream each tool result as SSE.

    The page reads ``tool_result`` events while the turn runs and the final
    ``final`` event carries the same payload a non-streaming request returns.
    The worker is not tied to the connection: a reload or a closed tab must not
    stop the work or lose the answer, so the turn runs to its end and a later
    page can read the buffered events and final payload with
    ``/api/chat/turn/<turn_id>``. Only ``/api/agent/cancel`` stops a turn.
    """
    turn_id = str(body.get("turn_id") or "").strip()[:100] or uuid.uuid4().hex
    body = {**body, "turn_id": turn_id}
    conversation_id = str(body.get("conversation_id") or "")
    _register_agent_turn(
        turn_id,
        resumable=True,
        conversation_id=conversation_id,
        kind="agent" if body.get("agent_mode") else "chat",
    )
    # The continuation turn now owns the conversation; clear the approval
    # hold only after the active turn is visible to the queue worker.
    if conversation_id and clear_task_queue_approval_hold(conversation_id):
        notify_task_queue_worker()

    @copy_current_request_context
    def work() -> None:
        payload: dict[str, Any] = {}
        status = 500
        try:
            current = body
            for attempt in range(MAX_STREAM_CONTINUATIONS):
                payload, status = _run_agent_turn(
                    current,
                    emit=lambda name, data: _publish_agent_event(turn_id, name, data),
                    continuation=continuation or attempt > 0,
                )
                # The turn's tool-call budget ran out: keep going on the server
                # so the answer does not depend on the page staying connected.
                if (
                    status == 202
                    and payload.get("continue_needed")
                    and isinstance(payload.get("new_messages"), list)
                ):
                    current = {
                        **current,
                        "messages": [
                            *(current.get("messages") or []),
                            *payload["new_messages"],
                        ],
                    }
                    continue
                break
            if status == 202 and payload.get("continue_needed"):
                # The turn ran out of rounds, so the answer is partial. Tell the
                # log instead of stopping without a trace.
                log_event(
                    "chat.stream_limit",
                    "The agent turn reached its continuation limit",
                    attempts=MAX_STREAM_CONTINUATIONS,
                )
        except Exception as exc:  # a stream must always end with an event
            log_event(
                "chat.stream_failed",
                "The agent stream failed",
                error=redact_secrets(str(exc))[:300],
            )
            payload = {"error": status_message(request_language(), "chat_failed")}
            status = 500
        finally:
            _publish_agent_final(turn_id, payload, status)

    threading.Thread(target=work, daemon=True).start()
    return _turn_event_response(turn_id)


TASK_QUEUE_WAKE = threading.Condition()
TASK_QUEUE_ACTIVE: set[str] = set()
TASK_QUEUE_ACTIVE_LOCK = threading.Lock()
_TASK_QUEUE_WORKER_STARTED = False
_TASK_QUEUE_WORKER_LOCK = threading.Lock()
_TASK_QUEUE_APP: Any = None


def notify_task_queue_worker() -> None:
    with TASK_QUEUE_WAKE:
        TASK_QUEUE_WAKE.notify_all()


def _conversation_has_active_turn(conversation_id: str) -> bool:
    now = time.time()
    with ACTIVE_AGENT_TURNS_LOCK:
        _prune_agent_turns(now)
        return any(
            state.get("resumable")
            and not state.get("done")
            and state.get("conversation_id") == conversation_id
            for state in ACTIVE_AGENT_TURNS.values()
        )


def _record_has_pending_approval(record: dict[str, Any], now: float) -> bool:
    messages = record.get("messages")
    if not isinstance(messages, list):
        return False
    for message in messages:
        if not isinstance(message, dict):
            continue
        request_item = message.get("tool_request")
        expires = message.get("approval_expires_at")
        if not isinstance(request_item, dict):
            continue
        if isinstance(expires, (int, float)) and float(expires) > now:
            return True
    return False


def _queue_assistant_message(payload: dict[str, Any]) -> dict[str, Any]:
    message: dict[str, Any] = {
        "role": "assistant",
        "content": str(payload.get("answer") or ""),
        "message_id": uuid.uuid4().hex,
        "queued": True,
    }
    for key in (
        "duration_ms",
        "usage",
        "reasoning",
        "model",
        "fallback_used",
        "tool_request",
        "tool_request_display",
        "question_request",
        "approval_id",
        "approval_expires_at",
    ):
        if payload.get(key) is not None:
            message[key] = payload[key]
    if payload.get("work_offer"):
        message["work_offer"] = True
        message["work_offer_until"] = int(time.time() * 1000) + 30_000
    return message


def _rollback_queued_user_message(conversation_id: str, message_id: str) -> None:
    try:
        remove_history_message(conversation_id, message_id)
    except Exception as exc:
        log_event(
            "queue.rollback_failed",
            "Could not remove a failed queued prompt from history",
            conversation=conversation_id,
            error=redact_secrets(str(exc))[:200],
        )


def _run_queued_turn(
    body: dict[str, Any], continuation: bool, language: str
) -> tuple[dict[str, Any], int]:
    app = _TASK_QUEUE_APP
    if app is not None:
        # The worker has no HTTP request of its own; a request context gives
        # shared helpers the page language the task was queued in.
        with app.test_request_context(headers={"X-Interface-Language": language}):
            return _run_agent_turn(body, continuation=continuation)
    return _run_agent_turn(body, continuation=continuation)


def _run_queued_task(conversation_id: str, task: dict[str, Any]) -> None:
    turn_id = str(task.get("turn_id") or "")
    status = 500
    payload: dict[str, Any] = {"error": "Queued task failed"}
    user_message_id = uuid.uuid4().hex
    registered = False
    try:
        path = find_history_file(conversation_id)
        record = read_history_file(path) if path else None
        if not record:
            fail_task_queue_running(conversation_id, turn_id)
            return
        kind = "agent" if record.get("kind") == "agent" else "chat"
        _register_agent_turn(
            turn_id,
            resumable=True,
            conversation_id=conversation_id,
            kind=kind,
        )
        registered = True
        base_messages = [
            dict(message)
            for message in (record.get("messages") or [])
            if isinstance(message, dict) and message.get("role") != "divider"
        ]
        user_message: dict[str, Any] = {
            "role": "user",
            "content": str(task.get("text") or ""),
            "message_id": user_message_id,
            "queued": True,
        }
        if isinstance(task.get("attachment"), dict):
            user_message["attachment"] = task["attachment"]
        skills = task.get("skills")
        if isinstance(skills, list) and skills:
            user_message["skill"] = str(skills[-1])
        append_history_messages(conversation_id, [user_message])
        settings = load_settings()
        language = normalize_language(settings.get("language"))
        body: dict[str, Any] = {
            "messages": base_messages + [user_message],
            "agent_mode": kind == "agent",
            "conversation_id": conversation_id,
            "turn_id": turn_id,
            "temporary": False,
            "lang": language,
        }
        if isinstance(skills, list) and skills:
            body["skills"] = skills
        current = body
        for attempt in range(MAX_STREAM_CONTINUATIONS):
            payload, status = _run_queued_turn(current, attempt > 0, language)
            if (
                status == 202
                and payload.get("continue_needed")
                and isinstance(payload.get("new_messages"), list)
            ):
                current = {
                    **current,
                    "messages": [
                        *(current.get("messages") or []),
                        *payload["new_messages"],
                    ],
                }
                continue
            break
        if status == 200:
            assistant = _queue_assistant_message(payload)
            append_history_messages(conversation_id, [assistant])
            complete_task_queue_running(conversation_id, turn_id)
            log_event(
                "queue.task_done",
                "Finished a queued chat task",
                conversation=conversation_id,
                turn_id=turn_id,
            )
        elif status == 409 and payload.get("cancelled"):
            action = cancel_action_for_running(conversation_id, turn_id)
            _rollback_queued_user_message(conversation_id, user_message_id)
            if action == "skip":
                complete_task_queue_running(conversation_id, turn_id)
            else:
                fail_task_queue_running(conversation_id, turn_id)
        else:
            _rollback_queued_user_message(conversation_id, user_message_id)
            fail_task_queue_running(conversation_id, turn_id)
            log_event(
                "queue.task_failed",
                "A queued chat task failed",
                conversation=conversation_id,
                turn_id=turn_id,
                status=status,
            )
    except Exception as exc:
        _rollback_queued_user_message(conversation_id, user_message_id)
        fail_task_queue_running(conversation_id, turn_id)
        log_event(
            "queue.task_error",
            "A queued chat task raised an error",
            conversation=conversation_id,
            turn_id=turn_id,
            error=redact_secrets(str(exc))[:200],
        )
    finally:
        if registered:
            _publish_agent_final(turn_id, payload, status)
        with TASK_QUEUE_ACTIVE_LOCK:
            TASK_QUEUE_ACTIVE.discard(conversation_id)
        notify_task_queue_worker()


def _start_next_queued_task(conversation_id: str) -> None:
    if not valid_task_queue_conversation_id(conversation_id):
        return
    with TASK_QUEUE_ACTIVE_LOCK:
        if conversation_id in TASK_QUEUE_ACTIVE:
            return
    state = task_queue_state(conversation_id)
    if (
        state.get("running")
        or state.get("paused")
        or not state.get("items")
        or state["items"][0].get("failed")
    ):
        return
    if _conversation_has_active_turn(conversation_id):
        return
    path = find_history_file(conversation_id)
    record = read_history_file(path) if path else None
    if not record:
        clear_task_queue_conversation(conversation_id)
        return
    if approval_hold_active(conversation_id):
        return
    if record.get("locked") or _record_has_pending_approval(record, time.time()):
        return
    turn_id = uuid.uuid4().hex
    task = pop_next_task(conversation_id, turn_id, time.time())
    if not task:
        return
    with TASK_QUEUE_ACTIVE_LOCK:
        TASK_QUEUE_ACTIVE.add(conversation_id)
    threading.Thread(
        target=_run_queued_task,
        args=(conversation_id, task),
        daemon=True,
        name="task-queue-turn",
    ).start()


def _task_queue_worker_loop() -> None:
    while True:
        try:
            for conversation_id in list_queue_conversation_ids():
                _start_next_queued_task(conversation_id)
        except Exception as exc:
            log_event(
                "queue.worker_error",
                "The task queue worker hit an error",
                error=redact_secrets(str(exc))[:200],
            )
        with TASK_QUEUE_WAKE:
            TASK_QUEUE_WAKE.wait(timeout=1.0)


def start_task_queue_worker(app: Any = None) -> None:
    global _TASK_QUEUE_WORKER_STARTED, _TASK_QUEUE_APP
    with _TASK_QUEUE_WORKER_LOCK:
        if app is not None:
            _TASK_QUEUE_APP = app
        if _TASK_QUEUE_WORKER_STARTED:
            return
        recover_stale_running()
        _TASK_QUEUE_WORKER_STARTED = True
        threading.Thread(
            target=_task_queue_worker_loop,
            daemon=True,
            name="task-queue-worker",
        ).start()


def _safe_api_value(value: Any, key: str = "") -> Any:
    """Remove traceback-shaped values before an internal payload reaches JSON."""
    lowered = key.lower()
    if lowered in {"traceback", "stack_trace", "stacktrace", "exception", "debug"}:
        return None
    if isinstance(value, dict):
        return {
            str(item_key): safe_value
            for item_key, item_value in value.items()
            if (safe_value := _safe_api_value(item_value, str(item_key))) is not None
        }
    if isinstance(value, list):
        return [_safe_api_value(item, key) for item in value]
    if isinstance(value, str):
        if "traceback (most recent call last)" in value.lower() or "\n" in value:
            return "Request failed"
        return redact_secrets(value)[:2_000]
    return value


def _safe_memory_run_result(result: Any) -> dict[str, Any]:
    """Return only the documented, non-exception fields from a memory run."""
    if not isinstance(result, dict):
        return {"ok": False, "status": "failed", "stats": {}}
    raw_stats = result.get("stats")
    safe_stats: dict[str, Any] = {}
    if isinstance(raw_stats, dict):
        numeric_fields = {
            "candidates_in_window",
            "clusters",
            "conversations",
            "evicted",
            "llm_calls",
            "messages",
            "merged_candidates",
            "new_candidates",
            "notes_written",
            "passed",
            "promoted",
            "scored",
        }
        for name in numeric_fields:
            value = raw_stats.get(name)
            if isinstance(value, (bool, int, float)):
                safe_stats[name] = value
        # Return the canonical constant, never the input string: a raw value
        # could come from an exception message and must not reach the response.
        kind = str(raw_stats.get("llm_error") or "")
        safe_stats["llm_error"] = next(
            (known for known in sorted(memory.LLM_ERROR_KINDS) if known == kind),
            "",
        )
        safe_stats["llm_skipped"] = bool(raw_stats.get("llm_skipped"))
    safe_promoted = []
    for item in (
        result.get("promoted", []) if isinstance(result.get("promoted"), list) else []
    ):
        if not isinstance(item, dict):
            continue
        safe_promoted.append(
            {
                "id": str(item.get("id") or "")[:100],
                "text": redact_secrets(str(item.get("text") or ""))[:400],
                "score": item.get("score")
                if isinstance(item.get("score"), (int, float))
                else 0,
                "theme": str(item.get("theme") or "")[:100],
            }
        )
    return {
        "ok": bool(result.get("ok")),
        "run_id": str(result.get("run_id") or "")[:100],
        "status": str(result.get("status") or "")[:40],
        "dry_run": bool(result.get("dry_run")),
        "stats": safe_stats,
        "promoted": safe_promoted,
        "capabilities": _safe_api_value(result.get("capabilities"), "capabilities")
        or {},
    }


def _json_status(payload: dict[str, Any], status: int) -> Response:
    """Return one JSON body with an explicit status as a single Response.

    Flask accepts a ``(body, status)`` tuple, but the tests and some callers
    invoke the view directly and expect a response object with ``status_code``,
    so the status is set on the response instead.
    """
    return Response(
        json.dumps(_safe_api_value(payload), ensure_ascii=False),
        status=status,
        mimetype="application/json",
    )


@index_bp.post("/api/chat")
def chat():
    """Answer one chat turn, retrying once with the configured fallback."""
    limited = rate_limit_response("chat")
    if limited:
        return limited
    body = request.get_json(silent=True) or {}
    messages = body.get("messages")
    if not messages or not isinstance(messages, list):
        return _json_status(
            {"error": status_message(request_language(), "chat_message_required")},
            400,
        )
    if _wants_stream(body):
        return _stream_agent_response(body)
    payload, status = _run_agent_turn(body)
    return _json_status(payload, status)


@index_bp.get("/api/chat/turn/<turn_id>")
def chat_turn_stream(turn_id: str):
    """Attach to a turn this browser started, such as after a reload.

    A turn is not tied to its first connection, so the page stores its turn id
    and reads the buffered events and final answer here when it comes back.
    """
    turn_id = turn_id.strip()[:100]
    after = request.args.get("after", type=int) or 0
    # Check and attach under one lock: a turn pruned between the two calls would
    # otherwise answer a page that was told the turn still exists.
    with ACTIVE_AGENT_TURNS_LOCK:
        if turn_id not in ACTIVE_AGENT_TURNS:
            return _json_status(
                {"error": status_message(request_language(), "turn_not_found")}, 404
            )
        return _turn_event_response(turn_id, after=max(0, after))


# How often an idle change stream reassures the proxy that it is still open.
LIVE_KEEPALIVE_SECONDS = 20
# A scan of the history files runs at most this often; the page asks when it
# loads and on every approval event, and the files change slowly.
APPROVAL_SCAN_SECONDS = 2.0
_APPROVALS_CACHE: dict[str, Any] = {"at": 0.0, "items": []}


def _approvals_changed() -> None:
    """Tell every page that the waiting approvals may have changed.

    The scan cache is dropped too: a page that asks at once must not receive
    the list from before this change.
    """
    _APPROVALS_CACHE["at"] = 0.0
    live.publish("approvals")


def _pending_approvals() -> list[dict[str, Any]]:
    """List the tool approvals that are still waiting, oldest file first.

    The stored message is the source of truth: the approval token lives in the
    conversation record, so a second device can offer the same button.
    """
    now = time.time()
    if now - float(_APPROVALS_CACHE.get("at") or 0) < APPROVAL_SCAN_SECONDS:
        return list(_APPROVALS_CACHE.get("items") or [])
    items: list[dict[str, Any]] = []
    try:
        paths = sorted(HISTORY_ROOT.rglob("*.json"))
    except OSError:
        paths = []
    for path in paths:
        record = read_history_file(path)
        if not record:
            continue
        messages = record.get("messages")
        if not isinstance(messages, list):
            continue
        for message in messages:
            if not isinstance(message, dict):
                continue
            request_item = message.get("tool_request")
            expires = message.get("approval_expires_at")
            if not isinstance(request_item, dict):
                continue
            if not isinstance(expires, (int, float)) or float(expires) <= now:
                continue
            items.append(
                {
                    "conversation_id": str(record.get("id") or ""),
                    "title": str(record.get("title") or "")[:100],
                    "tool": str(request_item.get("name") or "")[:60],
                    "expires_at": float(expires),
                }
            )
    items = items[:20]
    _APPROVALS_CACHE["at"] = now
    _APPROVALS_CACHE["items"] = items
    return list(items)


@index_bp.get("/api/live/state")
def live_state():
    """Report the work and the waiting approvals that every page follows."""
    now = time.time()
    with ACTIVE_AGENT_TURNS_LOCK:
        _prune_agent_turns(now)
        turns = [
            {
                "conversation_id": str(state.get("conversation_id") or ""),
                "kind": str(state.get("kind") or "chat"),
                "started_at": float(state.get("started_at") or 0),
            }
            for state in ACTIVE_AGENT_TURNS.values()
            if state.get("resumable")
            and not state.get("done")
            and state.get("conversation_id")
        ]
    return no_store(jsonify({"turns": turns, "approvals": _pending_approvals()}))


@index_bp.get("/api/live")
def live_changes():
    """Stream a change event to every open page when server data changes.

    The event names the views that changed, so the page refreshes the one it
    shows at once instead of waiting for its timed poll. It carries no user
    data, and an idle stream sends only a comment to keep proxies from closing
    it.
    """

    # A paired device counts as online while one of its visible pages holds
    # this stream, so the device list in Settings can show who is connected.
    session = current_auth_session() or {}
    session_id = str(session.get("id") or "")

    def generate():
        if session_id:
            live.stream_open(session_id)
        try:
            position = live.revision()
            # The browser waits this long before it opens a dropped stream again.
            yield "retry: 3000\n\n"
            yield ": connected\n\n"
            while True:
                previous = position
                position, topics = live.wait_since(
                    position, timeout=LIVE_KEEPALIVE_SECONDS
                )
                if position == previous:
                    # No change arrived, or the reader fell further behind than the
                    # buffer: keep the connection open and let the page poll.
                    yield ": keepalive\n\n"
                    continue
                payload = {"revision": position, "topics": list(topics)}
                yield f"event: change\ndata: {json.dumps(payload)}\n\n"
        finally:
            if session_id:
                live.stream_close(session_id)

    response = Response(stream_with_context(generate()), mimetype="text/event-stream")
    response.headers["Cache-Control"] = "no-store"
    # A reverse proxy must not buffer the stream, or a change arrives late.
    response.headers["X-Accel-Buffering"] = "no"
    return response


@index_bp.post("/api/agent/continue")
def agent_continue():
    """Resume an agent turn whose tool-call budget ran out.

    The page posts the transcript back (it owns the history), so the server never
    needs a saved checkpoint and a continuation cannot overwrite a conversation
    the client is still editing.
    """
    limited = rate_limit_response("chat")
    if limited:
        return limited
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("messages"), list) or not body.get("messages"):
        return _json_status(
            {"error": status_message(request_language(), "agent_continue_invalid")},
            400,
        )
    if _wants_stream(body):
        return _stream_agent_response(body, continuation=True)
    payload, status = _run_agent_turn(body, continuation=True)
    return _json_status(payload, status)


@index_bp.post("/api/agent/cancel")
def agent_cancel():
    """Ask a running agent turn to stop at its next checkpoint."""
    body = request.get_json(silent=True) or {}
    turn_id = str(body.get("turn_id") or "").strip()[:100]
    if not turn_id:
        return jsonify(
            {
                "ok": False,
                "error": status_message(request_language(), "agent_turn_required"),
            }
        ), 400
    _cancel_agent_turn(turn_id)
    log_event(
        "agent.cancel_requested", "Cancel requested for an agent turn", turn_id=turn_id
    )
    return jsonify({"ok": True, "turn_id": turn_id, "cancelled": True})
