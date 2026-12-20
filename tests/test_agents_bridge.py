"""Tests for the Codex / Claude Code MCP bridge (openharness.mcp.agents_bridge)."""

from __future__ import annotations

import json

import pytest

from openharness.mcp import agents_bridge as bridge


def test_parse_codex_jsonl():
    out = "\n".join(
        json.dumps(e)
        for e in [
            {"type": "thread.started", "thread_id": "t1"},
            {"type": "item.completed", "item": {"type": "command_execution", "command": "cat a.py", "exit_code": 0}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "first"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "final answer"}},
            {"type": "turn.completed", "usage": {"output_tokens": 5}},
        ]
    )
    result = bridge.parse_codex_jsonl("2026 WARN noise\n" + out)
    assert result["text"] == "final answer"
    assert result["thread_id"] == "t1"
    assert result["commands"] == [{"command": "cat a.py", "exit_code": 0}]
    assert result["usage"] == {"output_tokens": 5}
    assert result["errors"] == []


def test_parse_codex_jsonl_errors():
    out = json.dumps({"type": "turn.failed", "error": {"message": "rate limited"}})
    assert bridge.parse_codex_jsonl(out)["errors"] == ["rate limited"]


def test_parse_claude_json_ok_and_error():
    ok = json.dumps({"type": "result", "is_error": False, "result": "fine", "session_id": "s", "num_turns": 2})
    assert bridge.parse_claude_json(ok)["text"] == "fine"
    bad = json.dumps({"type": "result", "is_error": True, "result": "Max turns reached"})
    parsed = bridge.parse_claude_json(bad)
    assert parsed["text"] == "" and parsed["errors"] == ["Max turns reached"]
    assert bridge.parse_claude_json("not json")["errors"]


@pytest.mark.asyncio
async def test_write_modes_require_opt_in(monkeypatch, tmp_path):
    monkeypatch.delenv(bridge.ALLOW_WRITE_ENV, raising=False)
    with pytest.raises(ValueError, match=bridge.ALLOW_WRITE_ENV):
        await bridge.codex_run("x", cwd=str(tmp_path), sandbox="workspace-write")
    with pytest.raises(ValueError, match=bridge.ALLOW_WRITE_ENV):
        await bridge.claude_run("x", cwd=str(tmp_path), permission_mode="acceptEdits")


@pytest.mark.asyncio
async def test_codex_run_builds_read_only_command(monkeypatch, tmp_path):
    seen = {}

    async def fake_run(args, *, cwd, timeout_s):
        seen["args"] = args
        return 0, json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}}), ""

    monkeypatch.setenv("CODEX_BIN", "/bin/codex-fake")
    monkeypatch.setattr(bridge, "_run", fake_run)
    result = await bridge.codex_run("hello", cwd=str(tmp_path))
    assert result["ok"] and result["text"] == "ok"
    args = seen["args"]
    assert args[:2] == ["/bin/codex-fake", "exec"]
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert "danger-full-access" not in args and args[-1] == "hello"
