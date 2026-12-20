"""Embed OpenHarness (and Claude Code) in an OpenAI Agents SDK app.

    pip install openai-agents
    export OPENAI_API_KEY=...
    python openai_agents_sdk_example.py /path/to/repo "Is add() in calc.py correct?"
"""

import asyncio
import shutil
import sys

from agents import Agent, Runner
from agents.mcp import MCPServerStdio


async def main(repo: str, question: str) -> None:
    # Delegated agent runs take minutes: raise the 5s default session timeout.
    async with MCPServerStdio(
        name="openharness",
        params={"command": shutil.which("openharness-mcp") or "openharness-mcp", "args": []},
        client_session_timeout_seconds=900,
    ) as openharness, MCPServerStdio(
        name="agents",
        params={"command": shutil.which("openharness-agents-mcp") or "openharness-agents-mcp", "args": []},
        client_session_timeout_seconds=900,
    ) as other_agents:
        agent = Agent(
            name="Orchestrator",
            instructions=(
                f"Delegate code questions about {repo} to run_agent (OpenHarness) or "
                "claude_run (Claude Code), always passing cwd. Report what they found."
            ),
            mcp_servers=[openharness, other_agents],
        )
        result = await Runner.run(agent, question)
        print(result.final_output)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2]))
