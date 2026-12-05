"""A2A Agent Card for the platform (A2A protocol 1.0.0).

The card is served at /.well-known/agent-card.json. Its preferred interface
is the A2A JSON-RPC endpoint /a2a (see a2a_server.py); the MCP endpoint /mcp
follows as a second interface, with the MCP specification as a custom
protocol binding. The skills are the tools that /mcp lists, under the same
names.

Spec: https://a2a-protocol.org/latest/specification/
"""

from typing import Any, Dict, Iterable, List

import mcp_protocol

CARD_PATH = "/.well-known/agent-card.json"
A2A_PATH = "/a2a"
A2A_VERSION = "1.0"

MCP_SPEC = "https://modelcontextprotocol.io/specification/"

# Words that route a text message to a service's tool, and an example message
# for each. The examples are part of the card and must route to their skill.
SKILL_HINTS: Dict[str, Dict[str, Any]] = {
    "mindful": {
        "keywords": ["mindful", "mindfulness", "calm", "inspiration", "inspire"],
        "examples": ["Give me a mindful sentence"],
    },
    "emoji-oracle": {
        "keywords": ["emoji", "oracle"],
        "examples": ["Ask the emoji oracle"],
    },
    "fortune": {
        "keywords": ["fortune", "cookie"],
        "examples": ["Open a fortune cookie"],
    },
    "timestamp": {
        "keywords": ["timestamp", "time", "schedule"],
        "examples": ["Pick a random time tomorrow evening"],
    },
    "weather": {
        "keywords": ["weather", "forecast"],
        "examples": ["What's the weather forecast?"],
    },
    "lucky-numbers": {
        "keywords": ["lucky", "numbers", "lottery"],
        "examples": ["Lucky numbers for the lottery"],
    },
}


def keywords(service_name: str) -> List[str]:
    """Routing words of a service; the parts of its name if it has no hints."""
    hints = SKILL_HINTS.get(service_name)
    return hints["keywords"] if hints else service_name.split("-")


def active_tools(services: Iterable[Any]):
    """(skill id, service, tool) for each tool of an active service."""
    for service in services:
        if service.get_status() != "active":
            continue
        for tool in service.get_tools():
            yield f"{service.name}_{tool['name']}", service, tool


def _interfaces(base_url: str) -> List[Dict[str, str]]:
    """/a2a first (the preferred interface), then /mcp once per MCP revision."""
    a2a = {
        "url": f"{base_url}{A2A_PATH}",
        "protocolBinding": "JSONRPC",
        "protocolVersion": A2A_VERSION,
    }
    mcp = [
        {
            "url": f"{base_url}/mcp",
            "protocolBinding": MCP_SPEC + version,
            "protocolVersion": version,
        }
        for version in mcp_protocol.SUPPORTED_VERSIONS
    ]
    return [a2a, *mcp]


def _skills(services: Iterable[Any]) -> List[Dict[str, Any]]:
    """One skill per tool of an active service, named like in /mcp tools/list."""
    skills = []
    for skill_id, service, tool in active_tools(services):
        skill = {
            "id": skill_id,
            "name": tool["name"].replace("_", " ").capitalize(),
            "description": tool["description"],
            "tags": [service.name, *keywords(service.name)],
        }
        examples = SKILL_HINTS.get(service.name, {}).get("examples")
        if examples:
            skill["examples"] = examples
        skills.append(skill)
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
            "Over A2A, send a text message: its words pick the skill (see each skill's tags and "
            "examples). To pick a skill directly, set metadata.skillId to the skill id and put the "
            "tool arguments into a data part. Over MCP, call the skills as tools on /mcp."
        ),
        "supportedInterfaces": _interfaces(base_url),
        "version": version,
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "extendedAgentCard": False,
        },
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["text/plain"],
        "skills": _skills(services),
        "documentationUrl": f"{base_url}/examples/",
        "iconUrl": f"{base_url}/static/favicon/android-chrome-192x192.png",
    }
