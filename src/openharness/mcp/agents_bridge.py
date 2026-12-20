"""MCP server that lets any MCP client delegate tasks to Codex CLI and Claude Code.

Newer Codex CLI releases no longer ship ``codex mcp-server``; their embeddable
surfaces are ``codex exec --json`` and the JSON-RPC ``codex app-server``. This
bridge wraps the headless CLIs of both agents so that OpenHarness (via
``--mcp-config``), Claude Code, Codex itself, or an Agents SDK app can call
"the other agent" as a plain MCP tool.

Run with ``oh mcp serve-agents`` or ``openharness-agents-mcp``.

Safety: both tools are read-only by default (Codex ``--sandbox read-only``,
Claude ``--permission-mode plan``). Write access is opt-in for whoever launches
the server, via ``AGENT_BRIDGE_ALLOW_WRITE=1``. Codex's ``danger-full-access``
sandbox and Claude's permission bypass are never exposed.

Added by UBITS (https://ubits.tech) on top of HKUDS/OpenHarness (MIT).
Codex CLI is (c) OpenAI, Apache-2.0; Claude Code is (c) Anthropic.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from openharness.mcp.server import _resolve_cwd

ALLOW_WRITE_ENV = "AGENT_BRIDGE_ALLOW_WRITE"

mcp = FastMCP(
    "agent-bridge",
    instructions=(
        "Delegate a self-contained task to another coding agent: codex_run (OpenAI "
        "Codex CLI) or claude_run (Claude Code). Each call starts a fresh session "
        "with no memory of this conversation, so put every needed detail in the "
        "prompt. Calls are read-only unless the server allows writes."
    ),
)


def _writes_allowed() -> bool:
    return os.environ.get(ALLOW_WRITE_ENV, "").lower() in {"1", "true", "yes"}


def _require_binary(name: str, override_env: str) -> str:
    path = os.environ.get(override_env) or shutil.which(name)
    if not path:
        raise RuntimeError(f"`{name}` not found on PATH (or set {override_env}).")
    return path


async def _run(args: list[str], *, cwd: str, timeout_s: float) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL,  # both CLIs block reading a non-tty stdin otherwise
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "NO_COLOR": "1"},
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise TimeoutError(f"agent did not finish within {timeout_s:.0f}s")
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


def parse_codex_jsonl(stdout: str) -> dict[str, Any]:
    """Fold ``codex exec --json`` events into one result."""
    messages: list[str] = []
    commands: list[dict[str, Any]] = []
    errors: list[str] = []
    thread_id = None
    usage = None
    for line in stdout.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        item = event.get("item") or {}
        if kind == "thread.started":
            thread_id = event.get("thread_id")
        elif kind == "item.completed" and item.get("type") == "agent_message":
            messages.append(item.get("text", ""))
        elif kind == "item.completed" and item.get("type") == "command_execution":
            commands.append({"command": item.get("command"), "exit_code": item.get("exit_code")})
        elif kind == "turn.completed":
            usage = event.get("usage")
        elif kind in {"error", "turn.failed"}:
            err = event.get("message") or (event.get("error") or {}).get("message")
            errors.append(str(err or event))
    return {
        "text": messages[-1] if messages else "",
        "messages": messages,
        "commands": commands,
        "errors": errors,
        "thread_id": thread_id,
        "usage": usage,
    }


@mcp.tool()
async def codex_run(
    prompt: str,
    cwd: str | None = None,
    sandbox: Literal["read-only", "workspace-write"] = "read-only",
    model: str | None = None,
    timeout_s: int = 900,
) -> dict[str, Any]:
    """Run a one-shot OpenAI Codex CLI session (`codex exec`) and return its answer.

    Args:
        prompt: The full task for Codex.
        cwd: Directory Codex works in.
        sandbox: 'read-only' (default) or 'workspace-write' (needs
            AGENT_BRIDGE_ALLOW_WRITE=1 on the server).
        model: Optional Codex model override.
        timeout_s: Wall-clock limit.
    """
    if sandbox != "read-only" and not _writes_allowed():
        raise ValueError(f"sandbox={sandbox!r} needs {ALLOW_WRITE_ENV}=1 on the server.")
    workdir = _resolve_cwd(cwd)
    args = [
        _require_binary("codex", "CODEX_BIN"),
        "exec", "--json", "--ephemeral", "--skip-git-repo-check",
        "--sandbox", sandbox, "--cd", workdir,
    ]
    if model:
        args += ["--model", model]
    args.append(prompt)
    code, out, err = await _run(args, cwd=workdir, timeout_s=timeout_s)
    result = parse_codex_jsonl(out)
    result["exit_code"] = code
    if code != 0:
        result["errors"].append(err.strip()[-2000:] or f"codex exited with {code}")
    result["ok"] = code == 0 and not result["errors"] and bool(result["text"])
    return result


def parse_claude_json(stdout: str) -> dict[str, Any]:
    """Parse ``claude -p --output-format json`` output."""
    try:
        data = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
    except json.JSONDecodeError:
        return {"text": "", "errors": [stdout.strip()[-2000:]], "session_id": None}
    errors = [str(data.get("result"))] if data.get("is_error") else []
    return {
        "text": "" if errors else str(data.get("result") or ""),
        "errors": errors,
        "session_id": data.get("session_id"),
        "num_turns": data.get("num_turns"),
        "total_cost_usd": data.get("total_cost_usd"),
    }


@mcp.tool()
async def claude_run(
    prompt: str,
    cwd: str | None = None,
    permission_mode: Literal["plan", "acceptEdits"] = "plan",
    model: str | None = None,
    max_turns: int = 12,
    timeout_s: int = 900,
) -> dict[str, Any]:
    """Run a one-shot Claude Code session (`claude -p`) and return its answer.

    Args:
        prompt: The full task for Claude.
        cwd: Directory Claude works in.
        permission_mode: 'plan' (read-only, default) or 'acceptEdits' (may edit
            files; needs AGENT_BRIDGE_ALLOW_WRITE=1 on the server).
        model: Optional model alias or ID (e.g. 'sonnet', 'opus').
        max_turns: Cap on agentic turns.
        timeout_s: Wall-clock limit.
    """
    if permission_mode != "plan" and not _writes_allowed():
        raise ValueError(f"permission_mode={permission_mode!r} needs {ALLOW_WRITE_ENV}=1 on the server.")
    workdir = _resolve_cwd(cwd)
    args = [
        _require_binary("claude", "CLAUDE_BIN"),
        "-p", prompt,
        "--output-format", "json",
        "--permission-mode", permission_mode,
        "--max-turns", str(max_turns),
    ]
    if model:
        args += ["--model", model]
    code, out, err = await _run(args, cwd=workdir, timeout_s=timeout_s)
    result = parse_claude_json(out)
    result["exit_code"] = code
    if code != 0 and not result["errors"]:
        result["errors"].append(err.strip()[-2000:] or f"claude exited with {code}")
    result["ok"] = code == 0 and not result["errors"] and bool(result["text"])
    return result


def main() -> None:
    """Entry point for ``openharness-agents-mcp`` (stdio transport)."""
    mcp.run()


if __name__ == "__main__":
    main()
