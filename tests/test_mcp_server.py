"""Tests for the OpenHarness MCP server bridge (openharness.mcp.server)."""

from __future__ import annotations

import json
import sys

import pytest

from openharness.mcp.server import _resolve_cwd, parse_stream_json


def _lines(*events: dict) -> str:
    return "\n".join(json.dumps(e) for e in events)


def test_parse_stream_json_final_text_and_tools():
    out = _lines(
        {"type": "system", "message": "hi"},
        {"type": "assistant_delta", "text": "Look"},
        {"type": "assistant_complete", "text": "Looking at files"},
        {"type": "tool_started", "tool_name": "read_file", "tool_input": {"path": "a.py"}},
        {"type": "tool_completed", "tool_name": "read_file", "output": "x", "is_error": False},
        {"type": "assistant_complete", "text": "Done: a.py defines x"},
    )
    result = parse_stream_json(out)
    assert result["text"] == "Done: a.py defines x"
    assert result["turns"] == ["Looking at files", "Done: a.py defines x"]
    assert result["tool_calls"] == [
        {"tool": "read_file", "input": {"path": "a.py"}, "is_error": False}
    ]
    assert result["errors"] == []


def test_parse_stream_json_surfaces_errors_and_ignores_noise():
    out = "warning: not json\n" + _lines(
        {"type": "error", "message": "API error: token expired", "recoverable": True}
    )
    result = parse_stream_json(out)
    assert result["text"] == ""
    assert result["errors"] == ["API error: token expired"]


def test_parse_stream_json_keeps_partial_turn():
    out = _lines({"type": "assistant_delta", "text": "par"}, {"type": "assistant_delta", "text": "tial"})
    assert parse_stream_json(out)["text"] == "partial"


def test_resolve_cwd_rejects_missing_dir(tmp_path):
    assert _resolve_cwd(str(tmp_path)) == str(tmp_path.resolve())
    with pytest.raises(ValueError):
        _resolve_cwd(str(tmp_path / "nope"))


@pytest.mark.asyncio
async def test_stdio_server_lists_tools():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "openharness.mcp.server"])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
    names = {t.name for t in tools.tools}
    assert {"run_agent", "dry_run", "list_providers"} <= names


@pytest.mark.asyncio
async def test_write_modes_require_opt_in(monkeypatch, tmp_path):
    from openharness.mcp.server import run_agent

    monkeypatch.delenv("OPENHARNESS_MCP_ALLOW_WRITE", raising=False)
    with pytest.raises(ValueError, match="OPENHARNESS_MCP_ALLOW_WRITE"):
        await run_agent("edit things", cwd=str(tmp_path), permission_mode="full_auto")


def test_mcp_config_sources_file_and_inline(tmp_path, monkeypatch):
    from openharness.mcp import config as mcp_config

    f = tmp_path / "mcp.json"
    f.write_text(json.dumps({"mcpServers": {"codex": {"command": "codex", "args": ["mcp-server"]}}}))
    inline = json.dumps({"mcpServers": {"web": {"type": "http", "url": "https://example.com/mcp"}}})
    servers = mcp_config.parse_mcp_config_sources([str(f), inline])
    assert set(servers) == {"codex", "web"}

    # setenv first so monkeypatch restores the original (unset) value afterwards.
    monkeypatch.setenv(mcp_config.CLI_MCP_SERVERS_ENV, "")
    mcp_config.export_cli_mcp_servers(servers)

    class _Settings:
        mcp_servers = {}

    merged = mcp_config.load_mcp_server_configs(_Settings(), [])
    assert merged["codex"].command == "codex"
    assert merged["web"].url == "https://example.com/mcp"

    with pytest.raises(ValueError):
        mcp_config.parse_mcp_config_sources([str(tmp_path / "missing.json")])
