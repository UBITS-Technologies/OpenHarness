"""Load MCP server config from settings, plugins and ``--mcp-config``."""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import TypeAdapter

from openharness.mcp.types import McpJsonConfig, McpServerConfig
from openharness.plugins.types import LoadedPlugin

# The CLI stores servers passed via --mcp-config here (as JSON) so that they
# also reach child processes such as the React TUI backend host.
CLI_MCP_SERVERS_ENV = "OPENHARNESS_CLI_MCP_SERVERS"

_SERVERS_ADAPTER = TypeAdapter(dict[str, McpServerConfig])


def parse_mcp_config_sources(sources: list[str]) -> dict[str, McpServerConfig]:
    """Parse ``--mcp-config`` values: each is a JSON file path or a JSON string.

    Accepts the ``{"mcpServers": {...}}`` shape used by Claude Code / plugins.
    Later sources override earlier ones with the same server name.
    """
    servers: dict[str, McpServerConfig] = {}
    for source in sources:
        text = source.strip()
        if not text.startswith("{"):
            path = Path(text).expanduser()
            if not path.is_file():
                raise ValueError(f"--mcp-config: not a JSON string or existing file: {source}")
            text = path.read_text(encoding="utf-8")
        try:
            parsed = McpJsonConfig.model_validate(json.loads(text))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"--mcp-config: invalid MCP config in {source[:80]!r}: {exc}") from exc
        servers.update(parsed.mcpServers)
    return servers


def export_cli_mcp_servers(servers: dict[str, McpServerConfig]) -> None:
    """Make --mcp-config servers visible to this process and its children."""
    os.environ[CLI_MCP_SERVERS_ENV] = _SERVERS_ADAPTER.dump_json(servers).decode()


def _cli_mcp_servers() -> dict[str, McpServerConfig]:
    raw = os.environ.get(CLI_MCP_SERVERS_ENV)
    if not raw:
        return {}
    return _SERVERS_ADAPTER.validate_json(raw)


def load_mcp_server_configs(settings, plugins: list[LoadedPlugin]) -> dict[str, object]:
    """Merge settings, plugin and --mcp-config server configs."""
    servers = dict(settings.mcp_servers)
    for plugin in plugins:
        if not plugin.enabled:
            continue
        for name, config in plugin.mcp_servers.items():
            servers.setdefault(f"{plugin.manifest.name}:{name}", config)
    servers.update(_cli_mcp_servers())
    return servers
