"""Tests for the A2A Agent Card at /.well-known/agent-card.json."""

import pytest
from fastapi.testclient import TestClient

import a2a_card
from multi_service_server import app, mcp_server

CARD_FIELDS = ["name", "description", "supportedInterfaces", "version", "capabilities",
               "defaultInputModes", "defaultOutputModes", "skills"]
INTERFACE_FIELDS = ["url", "protocolBinding", "protocolVersion"]
SKILL_FIELDS = ["id", "name", "description", "tags"]


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def get_card(client):
    r = client.get("/.well-known/agent-card.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    return r.json()


def mcp_tool_names(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    return [tool["name"] for tool in r.json()["result"]["tools"]]


def test_card_has_required_fields(client):
    card = get_card(client)
    for field in CARD_FIELDS:
        assert field in card, field
    for interface in card["supportedInterfaces"]:
        for field in INTERFACE_FIELDS:
            assert interface[field], field
    for skill in card["skills"]:
        for field in SKILL_FIELDS:
            assert skill[field], field


def test_a2a_interface_comes_first(client):
    interfaces = get_card(client)["supportedInterfaces"]
    assert interfaces[0] == {"url": "http://testserver/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}


def test_mcp_interfaces_follow(client):
    interfaces = get_card(client)["supportedInterfaces"][1:]
    assert [i["protocolVersion"] for i in interfaces] == ["2026-07-28", "2025-06-18"]
    for interface in interfaces:
        assert interface["url"] == "http://testserver/mcp"
        assert interface["protocolBinding"].startswith("https://modelcontextprotocol.io/specification/")


def test_skills_are_the_mcp_tools(client):
    skill_ids = [skill["id"] for skill in get_card(client)["skills"]]
    assert skill_ids
    assert sorted(skill_ids) == sorted(mcp_tool_names(client))


def test_skill_ids_are_callable_tools(client):
    skill = next(s for s in get_card(client)["skills"] if s["id"] == "weather_get_weather_forecast")
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                  "params": {"name": skill["id"], "arguments": {}}})
    assert "error" not in r.json()
    assert "weather" in skill["tags"]


def test_inactive_service_is_left_out(client):
    mcp_server.disable_service("weather")
    try:
        skill_ids = [skill["id"] for skill in get_card(client)["skills"]]
    finally:
        mcp_server.enable_service("weather")
    assert skill_ids
    assert not any(skill_id.startswith("weather_") for skill_id in skill_ids)


def test_public_url_from_config(client, monkeypatch):
    monkeypatch.setitem(mcp_server.config._config["server"], "public_url", "https://try-mcp.dev/")
    card = get_card(client)
    assert card["supportedInterfaces"][0]["url"] == "https://try-mcp.dev/a2a"
    assert card["supportedInterfaces"][1]["url"] == "https://try-mcp.dev/mcp"
    assert card["documentationUrl"] == "https://try-mcp.dev/examples/"


def test_icon_url_is_served(client):
    icon_url = get_card(client)["iconUrl"]
    assert client.get(icon_url.removeprefix("http://testserver")).status_code == 200


def test_no_v0_fields():
    card = a2a_card.build_agent_card("https://example.test", [], version="1.0.0")
    for field in ["url", "preferredTransport", "protocolVersion"]:
        assert field not in card
    assert card["skills"] == []


def test_capabilities(client):
    assert get_card(client)["capabilities"] == {"streaming": True, "pushNotifications": False,
                                                "extendedAgentCard": False}
