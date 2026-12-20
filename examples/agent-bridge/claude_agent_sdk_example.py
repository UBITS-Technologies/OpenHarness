"""Embed OpenHarness in a Claude Agent SDK app.

    pip install claude-agent-sdk
    python claude_agent_sdk_example.py /path/to/repo "Is add() in calc.py correct?"

Claude (via the Agent SDK) gets OpenHarness as an MCP tool and decides when
to delegate to it. Swap in `openharness-agents-mcp` to give it Codex instead.
"""

import asyncio
import shutil
import sys

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query


async def main(repo: str, question: str) -> None:
    options = ClaudeAgentOptions(
        cwd=repo,
        model="haiku",
        max_turns=6,
        mcp_servers={
            "openharness": {"type": "stdio", "command": shutil.which("openharness-mcp") or "openharness-mcp"},
        },
        # MCP tools are named mcp__<server>__<tool>; pre-approve only this one.
        allowed_tools=["mcp__openharness__run_agent"],
        system_prompt=(
            "You are an orchestrator. Do not read files yourself: delegate every "
            f"question to the run_agent tool with cwd={repo!r}, then report its answer."
        ),
    )
    async for message in query(prompt=question, options=options):
        if isinstance(message, ResultMessage):
            print(message.result)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2]))
