"""Expose OpenHarness as an MCP server.

This lets other agent harnesses (OpenAI Codex CLI, Claude Code, Claude Agent
SDK, OpenAI Agents SDK, or any MCP client) delegate a task to an OpenHarness
agent and get the result back as a tool call.

Run it with ``oh mcp serve`` (stdio transport) or ``openharness-mcp``.

Each tool call spawns a fresh ``oh -p ... --output-format stream-json``
subprocess, so calls are isolated from each other and from the server's own
process, and the active provider profile (``oh provider use ...``) is used
unless a model is passed explicitly.

Added by UBITS (https://ubits.tech) on top of HKUDS/OpenHarness (MIT).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

PermissionMode = Literal["plan", "default", "full_auto"]

_SERVER_INSTRUCTIONS = (
    "OpenHarness is a separate coding/chat agent with its own tools, skills, "
    "memory and model provider. Use run_agent to delegate a self-contained task "
    "to it in a given working directory. The default permission mode is 'plan' "
    "(read-only). 'default'/'full_auto' let it edit files and run commands and "
    "are only accepted when the server was started with OPENHARNESS_MCP_ALLOW_WRITE=1."
)

mcp = FastMCP("openharness", instructions=_SERVER_INSTRUCTIONS)


def _oh_base_cmd() -> list[str]:
    """Run the CLI with the same interpreter as this server."""
    return [sys.executable, "-m", "openharness"]


def _writes_allowed() -> bool:
    """Write-capable modes are opt-in for whoever launches the server."""
    return os.environ.get("OPENHARNESS_MCP_ALLOW_WRITE", "").lower() in {"1", "true", "yes"}


def _resolve_cwd(cwd: str | None) -> str:
    path = Path(cwd).expanduser() if cwd else Path.cwd()
    if not path.is_dir():
        raise ValueError(f"cwd does not exist or is not a directory: {path}")
    return str(path.resolve())


async def _run(
    args: list[str], *, cwd: str, timeout_s: float
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "NO_COLOR": "1"},
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise TimeoutError(f"OpenHarness did not finish within {timeout_s:.0f}s")
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


def parse_stream_json(stdout: str) -> dict[str, Any]:
    """Fold ``--output-format stream-json`` lines into one result object."""
    turns: list[str] = []
    deltas: list[str] = []
    tools: list[dict[str, Any]] = []
    errors: list[str] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "assistant_delta":
            deltas.append(event.get("text", ""))
        elif kind == "assistant_complete":
            turns.append(event.get("text", ""))
            deltas.clear()
        elif kind == "tool_started":
            tools.append({"tool": event.get("tool_name"), "input": event.get("tool_input")})
        elif kind == "tool_completed" and tools:
            tools[-1]["is_error"] = bool(event.get("is_error"))
        elif kind == "error":
            errors.append(str(event.get("message", "")))
    if deltas:  # stream ended mid-turn
        turns.append("".join(deltas))
    final = next((t for t in reversed(turns) if t.strip()), "")
    return {"text": final, "turns": turns, "tool_calls": tools, "errors": errors}


@mcp.tool()
async def run_agent(
    prompt: str,
    cwd: str | None = None,
    model: str | None = None,
    permission_mode: PermissionMode = "plan",
    max_turns: int = 12,
    append_system_prompt: str | None = None,
    timeout_s: int = 900,
) -> dict[str, Any]:
    """Delegate a task to an OpenHarness agent and return its final answer.

    Args:
        prompt: The full task. The agent has no other context, so include
            file paths, goals and constraints.
        cwd: Working directory for the agent (defaults to the server's cwd).
        model: Model alias or ID; defaults to the active provider profile.
        permission_mode: 'plan' (read-only, default), 'default', or
            'full_auto' (may edit files and run shell commands in cwd).
            Non-'plan' modes need OPENHARNESS_MCP_ALLOW_WRITE=1 on the server.
        max_turns: Cap on agentic turns.
        append_system_prompt: Extra instructions appended to the system prompt.
        timeout_s: Wall-clock limit for the whole run.
    """
    if permission_mode != "plan" and not _writes_allowed():
        raise ValueError(
            f"permission_mode={permission_mode!r} is disabled on this server. "
            "Use 'plan', or start the server with OPENHARNESS_MCP_ALLOW_WRITE=1."
        )
    workdir = _resolve_cwd(cwd)
    args = [
        *_oh_base_cmd(),
        "-p", prompt,
        "--output-format", "stream-json",
        "--permission-mode", permission_mode,
        "--max-turns", str(max_turns),
    ]
    if model:
        args += ["--model", model]
    if append_system_prompt:
        args += ["--append-system-prompt", append_system_prompt]
    code, out, err = await _run(args, cwd=workdir, timeout_s=timeout_s)
    result = parse_stream_json(out)
    result["exit_code"] = code
    result["cwd"] = workdir
    if code != 0 and err.strip():
        result["errors"].append(err.strip()[-2000:])
    result["ok"] = code == 0 and not result["errors"] and bool(result["text"])
    return result


@mcp.tool()
async def dry_run(prompt: str, cwd: str | None = None) -> str:
    """Preview what OpenHarness would load for a prompt (provider, auth, tools,
    skills, MCP servers) without calling a model or running tools."""
    workdir = _resolve_cwd(cwd)
    _, out, err = await _run(
        [*_oh_base_cmd(), "--dry-run", "-p", prompt], cwd=workdir, timeout_s=120
    )
    return out or err


@mcp.tool()
async def list_providers() -> str:
    """List OpenHarness provider profiles and which one is active ('*')."""
    _, out, err = await _run(
        [*_oh_base_cmd(), "provider", "list"], cwd=str(Path.home()), timeout_s=60
    )
    return out or err


def main() -> None:
    """Entry point for ``openharness-mcp`` (stdio transport)."""
    mcp.run()


if __name__ == "__main__":
    main()
