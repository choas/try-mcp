"""A2A Agent Card for the platform (A2A protocol 1.0.0).

The card is served at /.well-known/agent-card.json. The platform does not
speak A2A: the card only describes it. Its interfaces point at the MCP
endpoint with the MCP specification as a custom protocol binding, and its
skills are the tools that /mcp lists, under the same names.

Spec: https://a2a-protocol.org/latest/specification/
"""

from typing import Any, Dict, Iterable, List

import mcp_protocol

CARD_PATH = "/.well-known/agent-card.json"

MCP_SPEC = "https://modelcontextprotocol.io/specification/"


def _interfaces(base_url: str) -> List[Dict[str, str]]:
    """The /mcp endpoint, once per protocol revision. The first is the preferred one."""
    return [
        {
            "url": f"{base_url}/mcp",
            "protocolBinding": MCP_SPEC + version,
            "protocolVersion": version,
        }
        for version in mcp_protocol.SUPPORTED_VERSIONS
    ]


def _skills(services: Iterable[Any]) -> List[Dict[str, Any]]:
    """One skill per tool of an active service, named like in /mcp tools/list."""
    skills = []
    for service in services:
        if service.get_status() != "active":
            continue
        for tool in service.get_tools():
            skills.append({
                "id": f"{service.name}_{tool['name']}",
                "name": tool["name"].replace("_", " ").capitalize(),
                "description": tool["description"],
                "tags": [service.name, "mcp-tool"],
            })
    return skills


def build_agent_card(base_url: str, services: Iterable[Any], version: str) -> Dict[str, Any]:
    """Build the Agent Card.

    Args:
        base_url: Public URL of the platform, without a trailing slash
        services: The service objects behind /mcp
        version: Version of the platform
    """
    base_url = base_url.rstrip("/")
    return {
        "name": "Multi-Service MCP Platform",
        "description": (
            "Multi-service MCP platform with small example services (tools, prompts and resources). "
            "This is an MCP server, not an A2A agent: call the skills as MCP tools "
            "on the interface URL, with the skill id as tool name."
        ),
        "supportedInterfaces": _interfaces(base_url),
        "version": version,
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "extendedAgentCard": False,
        },
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["text/plain"],
        "skills": _skills(services),
        "documentationUrl": f"{base_url}/examples/",
        "iconUrl": f"{base_url}/static/favicon/android-chrome-192x192.png",
    }
