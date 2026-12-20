# Agent bridge: OpenHarness ⇄ Codex ⇄ Claude

This fork adds two MCP servers so that OpenHarness, OpenAI Codex CLI, Claude Code, and SDK-built agents can call each other as ordinary tools.

| Server | Command | Tools | Wraps |
|---|---|---|---|
| `openharness` | `openharness-mcp` (or `oh mcp serve`) | `run_agent`, `dry_run`, `list_providers` | `oh -p … --output-format stream-json` |
| `agents` | `openharness-agents-mcp` (or `oh mcp serve-agents`) | `codex_run`, `claude_run` | `codex exec --json`, `claude -p --output-format json` |

```
           ┌──────────── MCP ────────────┐
Claude Code ──► openharness-mcp ──► OpenHarness agent (any provider: Codex sub, Claude, Kimi, Ollama…)
Codex CLI   ──► openharness-mcp
OpenHarness ──► openharness-agents-mcp ──► codex exec  /  claude -p
SDK apps    ──► either server
```

Each tool call starts a fresh, isolated CLI process. The called agent has none of the caller's context, so the prompt has to carry every detail it needs.

## Safety model

* Read-only by default. `run_agent` runs in OpenHarness `plan` mode, `codex_run` runs with `--sandbox read-only`, and `claude_run` runs with `--permission-mode plan`.
* Write access is opt-in for whoever launches the server, not for the model calling it. Set `OPENHARNESS_MCP_ALLOW_WRITE=1` (for `openharness`) or `AGENT_BRIDGE_ALLOW_WRITE=1` (for `agents`) in the server's `env`.
* The bridge never exposes Codex's `danger-full-access` sandbox or Claude's permission bypass.
* The host's own approval prompts still apply. Codex asks before every MCP call in the TUI. In `codex exec` with no TTY there is nobody to ask, so the call is cancelled unless you approve the tool in `config.toml` (see below).

## Install

```bash
git clone https://github.com/UBITS-Technologies/OpenHarness && cd OpenHarness
python3 -m venv .venv && .venv/bin/pip install -e .
# Optional: reuse your Codex ChatGPT login as the OpenHarness model provider
.venv/bin/oh auth codex-login && .venv/bin/oh provider use codex
.venv/bin/oh provider edit codex --model <a model your Codex account serves>
```

## 1. Claude Code → OpenHarness / Codex

```bash
claude mcp add --scope user openharness -- /abs/path/.venv/bin/openharness-mcp
claude mcp add --scope user agents      -- /abs/path/.venv/bin/openharness-agents-mcp
```

The tools appear as `mcp__openharness__run_agent` and `mcp__agents__codex_run`. For headless runs, pre-approve them per invocation:

```bash
claude -p "Ask OpenHarness to review src/ for bugs" --allowedTools mcp__openharness__run_agent
```

For a project-scoped setup that you commit, put the same servers in `.mcp.json`. `examples/agent-bridge/mcp.json` has the shape.

## 2. Codex → OpenHarness / Claude

```bash
codex mcp add openharness -- /abs/path/.venv/bin/openharness-mcp
codex mcp add agents      -- /abs/path/.venv/bin/openharness-agents-mcp
```

In the interactive `codex` TUI, Codex asks before each call. For non-interactive `codex exec`, you can choose to approve specific tools in `~/.codex/config.toml`:

```toml
[mcp_servers.openharness.tools.run_agent]
approval_mode = "approve"   # safe while OPENHARNESS_MCP_ALLOW_WRITE is unset (plan-only)
```

> Note: recent Codex releases removed `codex mcp-server`. To let other agents call Codex, use the `agents` bridge (`codex_run`), or `codex app-server` (JSON-RPC) for deeper IDE-style integrations.

## 3. OpenHarness → Codex / Claude

```bash
oh --mcp-config examples/agent-bridge/mcp.json -p "Ask codex_run to explain calc.py"
# or persist it:
oh mcp add agents '{"type":"stdio","command":"openharness-agents-mcp"}'
```

`--mcp-config` accepts a file path or an inline JSON string, in the `{"mcpServers": {...}}` shape. The flag was declared upstream but never wired up; this fork implements it.

## 4. Inside your own agents (SDKs)

* Claude Agent SDK: `examples/agent-bridge/claude_agent_sdk_example.py`. Pass `mcp_servers={"openharness": {"type": "stdio", "command": "openharness-mcp"}}` and `allowed_tools=["mcp__openharness__run_agent"]`.
* OpenAI Agents SDK: `examples/agent-bridge/openai_agents_sdk_example.py`. Use `MCPServerStdio(...)` and raise `client_session_timeout_seconds`, because the 5 s default is far shorter than an agent run.
* Any MCP client, such as the official `mcp` Python/TS SDKs, LangGraph, or Cursor, can launch the same stdio commands.

## Tool reference

`run_agent(prompt, cwd?, model?, permission_mode="plan", max_turns=12, append_system_prompt?, timeout_s=900)` returns `{ok, text, turns, tool_calls, errors, exit_code, cwd}`.

`codex_run(prompt, cwd?, sandbox="read-only", model?, timeout_s=900)` returns `{ok, text, messages, commands, errors, thread_id, usage, exit_code}`.

`claude_run(prompt, cwd?, permission_mode="plan", model?, max_turns=12, timeout_s=900)` returns `{ok, text, errors, session_id, num_turns, total_cost_usd, exit_code}`.

`CODEX_BIN` / `CLAUDE_BIN` override the binaries that the bridge runs.

## Credits

* [HKUDS/OpenHarness](https://github.com/HKUDS/OpenHarness) (MIT) is the harness this fork builds on.
* [openai/codex](https://github.com/openai/codex) (Apache-2.0) is the Codex CLI that the bridge drives.
* [Claude Code](https://code.claude.com) by Anthropic is the agent behind `claude_run`.
* The bridge layer was added by [UBITS](https://ubits.tech).
