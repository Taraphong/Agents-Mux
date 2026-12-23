"""MCP configuration validation, limits, masking and tool naming."""

import pytest

from core.mcp.config import (
    MAX_PUBLIC_TOOL_NAME_CHARS,
    MCP_SECRET_MASK,
    McpConfigError,
    _arg_secret_indexes,
    masked_mcp_servers,
    mcp_config_hash,
    mcp_public_tool_name,
    mcp_secret_values,
    mcp_tool_allowlisted,
    normalize_mcp_servers,
    validate_mcp_servers,
)


def stdio_server(**overrides):
    server = {
        "label": "Local",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "server"],
        "env": {"TOKEN": "secret"},
        "url": "",
        "headers": {},
        "enabled": True,
        "tool_allowlist": [],
        "timeout_seconds": 30,
    }
    server.update(overrides)
    return server


def http_server(**overrides):
    server = {
        "label": "Remote",
        "transport": "http",
        "url": "https://mcp.example/mcp",
        "headers": {"Authorization": "Bearer secret"},
        "enabled": True,
    }
    server.update(overrides)
    return server


def test_a_valid_stdio_server_normalizes_and_trims():
    result = validate_mcp_servers(
        {
            "github": {
                "label": "  GitHub MCP  ",
                "transport": "stdio",
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-github"],
                "env": {"GITHUB_TOKEN": "tok"},
                "timeout_seconds": 9999,
                "tool_allowlist": ["list_issues", "list_issues"],
            }
        }
    )
    server = result["github"]
    assert server["label"] == "GitHub MCP"
    assert server["timeout_seconds"] == 600
    assert server["tool_allowlist"] == ["list_issues"]
    assert server["env"] == {"GITHUB_TOKEN": "tok"}
    assert server["enabled"] is True


def test_http_accepts_https_and_loopback_http_only():
    valid = validate_mcp_servers(
        {
            "remote": http_server(),
            "local": http_server(url="http://127.0.0.1:8765/mcp"),
            "localhost": http_server(url="http://localhost:9000/mcp"),
        }
    )
    assert valid["remote"]["url"] == "https://mcp.example/mcp"
    assert valid["local"]["url"] == "http://127.0.0.1:8765/mcp"
    assert valid["localhost"]["transport"] == "http"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org/mcp",
        "ftp://example.org/mcp",
        "https://user:pass@example.org/mcp",
        "",
        "not-a-url",
    ],
)
def test_http_rejects_insecure_or_malformed_urls(url):
    with pytest.raises(McpConfigError):
        validate_mcp_servers({"remote": http_server(url=url)})


@pytest.mark.parametrize(
    "server_id",
    ["", "GitHub", "with space", "-leading", "a" * 40, "bad.dot"],
)
def test_invalid_server_ids_are_rejected(server_id):
    with pytest.raises(McpConfigError):
        validate_mcp_servers({server_id: stdio_server()})


def test_stdio_requires_a_command_and_valid_env_names():
    with pytest.raises(McpConfigError):
        validate_mcp_servers({"local": stdio_server(command="")})
    with pytest.raises(McpConfigError):
        validate_mcp_servers({"local": stdio_server(env={"BAD-NAME": "x"})})
    with pytest.raises(McpConfigError):
        validate_mcp_servers({"local": stdio_server(env={"NUL\x00": "x"})})


def test_headers_reject_control_characters_and_unknown_transport():
    with pytest.raises(McpConfigError):
        validate_mcp_servers(
            {"remote": http_server(headers={"X-Test": "value\r\nInjected: 1"})}
        )
    with pytest.raises(McpConfigError):
        validate_mcp_servers({"local": stdio_server(transport="websocket")})
    with pytest.raises(McpConfigError):
        validate_mcp_servers({"local": "not an object"})


def test_one_bad_server_rejects_the_save():
    with pytest.raises(McpConfigError):
        validate_mcp_servers(
            {"good": stdio_server(), "bad": stdio_server(transport="sse")}
        )


def test_lenient_normalization_drops_bad_entries_on_load():
    servers = normalize_mcp_servers(
        {"good": stdio_server(), "bad": stdio_server(command="")}
    )
    assert list(servers) == ["good"]


def test_masked_servers_hide_every_secret_value():
    settings = {
        "mcp_servers": validate_mcp_servers(
            {
                "local": stdio_server(env={"TOKEN": "super-secret"}),
                "remote": http_server(headers={"Authorization": "Bearer top-secret"}),
            }
        )
    }
    masked = masked_mcp_servers(settings)
    assert masked["local"]["env"] == {"TOKEN": MCP_SECRET_MASK}
    assert masked["remote"]["headers"] == {"Authorization": MCP_SECRET_MASK}
    assert "super-secret" not in str(masked)
    assert "top-secret" not in str(masked)
    assert masked["local"]["has_env"] is True


def test_a_masked_secret_keeps_the_stored_value():
    previous = validate_mcp_servers({"local": stdio_server(env={"TOKEN": "old"})})
    updated = validate_mcp_servers(
        {"local": stdio_server(env={"TOKEN": MCP_SECRET_MASK, "NEW": "fresh"})},
        previous,
    )
    assert updated["local"]["env"] == {"TOKEN": "old", "NEW": "fresh"}
    removed = validate_mcp_servers({"local": stdio_server(env={})}, previous)
    assert removed["local"]["env"] == {}


def test_a_mask_without_a_stored_value_is_dropped():
    updated = validate_mcp_servers(
        {"local": stdio_server(env={"TOKEN": MCP_SECRET_MASK})}
    )
    assert updated["local"]["env"] == {}


def test_config_hash_changes_when_a_secret_changes():
    first = stdio_server(env={"TOKEN": "a"})
    second = stdio_server(env={"TOKEN": "b"})
    assert mcp_config_hash(first) != mcp_config_hash(second)
    assert mcp_config_hash(first) == mcp_config_hash(dict(first))


def test_public_tool_names_fit_provider_limits_and_stay_stable():
    short = mcp_public_tool_name("github", "list_issues")
    assert short == "mcp__github__list_issues"
    long_tool = "very_" * 30
    long_name = mcp_public_tool_name("github", long_tool)
    assert len(long_name) <= MAX_PUBLIC_TOOL_NAME_CHARS
    assert long_name == mcp_public_tool_name("github", long_tool)
    assert long_name != mcp_public_tool_name("github", long_tool + "x")


def test_tool_allowlist_empty_means_all_and_names_are_enforced():
    server = {"tool_allowlist": []}
    assert mcp_tool_allowlisted(server, "anything") is True
    assert mcp_tool_allowlisted({"tool_allowlist": ["echo"]}, "echo") is True
    assert mcp_tool_allowlisted({"tool_allowlist": ["echo"]}, "other") is False


def test_masked_servers_mask_every_stdio_arg_and_command():
    settings = {
        "mcp_servers": validate_mcp_servers(
            {
                "local": stdio_server(
                    command="mysql",
                    args=[
                        "-y",
                        "--token",
                        "secret-value",
                        "--token=inline-secret",
                        "--pass",
                        "hunter2",
                        "-p",
                        "short-secret",
                        "-pAttachedSecret",
                        "positional-token",
                        "server",
                    ],
                )
            }
        )
    }
    masked = masked_mcp_servers(settings)
    assert masked["local"]["command"] == MCP_SECRET_MASK
    assert masked["local"]["args"] == [
        f"{MCP_SECRET_MASK}#0",
        f"{MCP_SECRET_MASK}#1",
        f"{MCP_SECRET_MASK}#2",
        f"--token={MCP_SECRET_MASK}#3",
        f"{MCP_SECRET_MASK}#4",
        f"{MCP_SECRET_MASK}#5",
        f"{MCP_SECRET_MASK}#6",
        f"{MCP_SECRET_MASK}#7",
        f"{MCP_SECRET_MASK}#8",
        f"{MCP_SECRET_MASK}#9",
        f"{MCP_SECRET_MASK}#10",
    ]
    text = str(masked)
    for secret in (
        "mysql",
        "-y",
        "secret-value",
        "inline-secret",
        "hunter2",
        "short-secret",
        "AttachedSecret",
        "positional-token",
        "server",
    ):
        assert secret not in text


def test_secret_detection_handles_dash_values_pass_short_flags_and_help():
    args = [
        "--token",
        "-abc123",
        "--pass",
        "hunter2",
        "-p",
        "short",
        "-pAttached",
        "--help",
    ]
    assert _arg_secret_indexes(args) == {1, 3, 5, 6}
    assert _arg_secret_indexes(["--token", "--help"]) == set()


def test_saving_masked_args_keeps_the_stored_values():
    previous = validate_mcp_servers(
        {"local": stdio_server(args=["-y", "--token", "real-secret", "server"])}
    )
    masked = masked_mcp_servers({"mcp_servers": previous})
    assert masked["local"]["args"] == [
        f"{MCP_SECRET_MASK}#0",
        f"{MCP_SECRET_MASK}#1",
        f"{MCP_SECRET_MASK}#2",
        f"{MCP_SECRET_MASK}#3",
    ]
    updated = validate_mcp_servers(masked, previous)
    assert updated["local"]["args"] == ["-y", "--token", "real-secret", "server"]


def test_masked_args_stay_bound_after_deleting_reordering_or_editing_them():
    previous = validate_mcp_servers(
        {"local": stdio_server(args=["-y", "--token", "real-secret", "server"])}
    )
    deleted = validate_mcp_servers(
        {"local": stdio_server(args=["--token", f"{MCP_SECRET_MASK}#2", "server"])},
        previous,
    )
    assert deleted["local"]["args"] == ["--token", "real-secret", "server"]
    reordered = validate_mcp_servers(
        {"local": stdio_server(args=["server", "--token", f"{MCP_SECRET_MASK}#2"])},
        previous,
    )
    assert reordered["local"]["args"] == ["server", "--token", "real-secret"]
    edited = validate_mcp_servers(
        {"local": stdio_server(args=[f"{MCP_SECRET_MASK}#0", "new-arg"])},
        previous,
    )
    assert edited["local"]["args"] == ["-y", "new-arg"]


def test_a_mask_that_does_not_match_its_stored_argument_is_rejected():
    previous = validate_mcp_servers(
        {"local": stdio_server(args=["-y", "--token", "real-secret", "server"])}
    )
    with pytest.raises(McpConfigError):
        validate_mcp_servers(
            {"local": stdio_server(args=[f"--url={MCP_SECRET_MASK}#2"])},
            previous,
        )
    with pytest.raises(McpConfigError):
        validate_mcp_servers(
            {"local": stdio_server(args=[f"{MCP_SECRET_MASK}#9"])},
            previous,
        )


def test_masked_command_round_trips_and_secret_values_include_args_and_command():
    command = "sk-command-secret"
    previous = validate_mcp_servers(
        {
            "local": stdio_server(
                command=command,
                args=[
                    "--token",
                    "arg-secret-value",
                    "--api-key=key-secret-value",
                    "https://user:url-secret@example.org",
                ],
            )
        }
    )
    masked = masked_mcp_servers({"mcp_servers": previous})
    assert masked["local"]["command"] == MCP_SECRET_MASK
    assert command not in str(masked)
    restored = validate_mcp_servers(masked, previous)
    assert restored["local"]["command"] == command
    assert restored["local"]["args"] == previous["local"]["args"]
    values = mcp_secret_values({"mcp_servers": previous})
    for secret in (
        command,
        "arg-secret-value",
        "key-secret-value",
        "url-secret",
    ):
        assert secret in values


def test_secret_values_include_every_stdio_arg_and_command():
    previous = validate_mcp_servers(
        {
            "local": stdio_server(
                command="mysql",
                args=["-y", "-u", "root", "--pass", "hunter2", "-p", "short"],
            )
        }
    )
    values = mcp_secret_values({"mcp_servers": previous})
    for secret in ("mysql", "-y", "-u", "root", "--pass", "hunter2", "-p", "short"):
        assert secret in values
