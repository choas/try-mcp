"""Tests for the A2A JSON-RPC endpoint at /a2a (protocol 1.0)."""

import json

import pytest
from fastapi.testclient import TestClient

import a2a_server
from multi_service_server import app, mcp_server

HEADERS = {"A2A-Version": "1.0"}


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def rpc(client, method, params=None, headers=HEADERS, request_id=1):
    r = client.post("/a2a", json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
                    headers=headers)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    return r.json()


def message(*parts, **fields):
    return {"messageId": "msg-1", "role": "ROLE_USER", "parts": list(parts), **fields}


def send(client, *parts, headers=HEADERS, params=None, **fields):
    return rpc(client, "SendMessage", {"message": message(*parts, **fields), **(params or {})}, headers=headers)


def reply(response):
    assert "error" not in response, response
    return response["result"]["message"]


def reply_text(response):
    return "\n".join(part["text"] for part in reply(response)["parts"])


def card_skills(client):
    return client.get("/.well-known/agent-card.json").json()["skills"]


# SendMessage

def test_every_card_example_routes_to_its_skill(client):
    for skill in card_skills(client):
        for example in skill["examples"]:
            answer = reply(send(client, {"text": example}))
            assert answer["metadata"]["skillId"] == skill["id"], example
            assert answer["role"] == "ROLE_AGENT"
            assert answer["messageId"]
            assert answer["parts"][0]["text"]
            assert "isError" not in answer["metadata"], answer


def test_skill_id_in_text_wins(client):
    answer = reply(send(client, {"text": "please run fortune_get_fortune_cookie, not the weather"}))
    assert answer["metadata"]["skillId"] == "fortune_get_fortune_cookie"


def test_skill_id_in_metadata_with_data_part(client):
    answer = reply(send(client, {"data": {"scenario": "travel", "count": 3}},
                        metadata={"skillId": "lucky-numbers_generate_blessed_numbers"}))
    assert answer["metadata"] == {"skillId": "lucky-numbers_generate_blessed_numbers"}
    assert "travel" in answer["parts"][0]["text"].lower()


def test_skill_id_in_request_metadata(client):
    answer = reply(send(client, {"text": "anything"}, params={"metadata": {"skillId": "weather_get_weather_forecast"}}))
    assert answer["metadata"]["skillId"] == "weather_get_weather_forecast"


def test_unknown_skill_id(client):
    response = send(client, {"text": "hi"}, metadata={"skillId": "nope"})
    assert response["error"]["code"] == a2a_server.INVALID_PARAMS
    assert "weather_get_weather_forecast" in response["error"]["message"]


def test_missing_required_argument_is_asked_for(client):
    text = reply_text(send(client, {"text": "give me lucky numbers"}))
    assert "scenario (one of: lottery" in text


def test_tool_error_is_flagged(client):
    answer = reply(send(client, {"data": {"scenario": "lottery", "energy_level": "bogus"}},
                        metadata={"skillId": "lucky-numbers_generate_blessed_numbers"}))
    assert answer["metadata"]["isError"] is True


def test_no_match_answers_with_help(client):
    text = reply_text(send(client, {"text": "hello there"}))
    for skill in card_skills(client):
        assert skill["id"] in text


def test_context_id_is_kept_or_created(client):
    assert reply(send(client, {"text": "weather"}, contextId="ctx-42"))["contextId"] == "ctx-42"
    assert reply(send(client, {"text": "weather"}))["contextId"]


def test_inactive_service_is_not_routed(client):
    mcp_server.disable_service("weather")
    try:
        response = send(client, {"text": "weather forecast"})
    finally:
        mcp_server.enable_service("weather")
    assert reply(response).get("metadata", {}).get("skillId") != "weather_get_weather_forecast"


def test_arguments_from_text():
    tool = {"inputSchema": {"properties": {
        "scenario": {"type": "string", "enum": ["lottery", "career"]},
        "energy_level": {"type": "string", "enum": ["low", "high"]},
        "count": {"type": "integer"},
    }}}
    assert a2a_server.arguments_from_text("High energy career numbers, 5 please", tool) == \
        {"scenario": "career", "energy_level": "high"}


# Invalid SendMessage requests

@pytest.mark.parametrize("params, code", [
    ({}, a2a_server.INVALID_PARAMS),
    ({"message": {"role": "ROLE_USER", "parts": [{"text": "hi"}]}}, a2a_server.INVALID_PARAMS),
    ({"message": message({"text": "hi"}, role="ROLE_AGENT")}, a2a_server.INVALID_PARAMS),
    ({"message": message()}, a2a_server.INVALID_PARAMS),
    ({"message": message({"text": "hi"}, taskId="task-1")}, a2a_server.TASK_NOT_FOUND),
    ({"message": message({"raw": "aGk=", "mediaType": "image/png"})}, a2a_server.CONTENT_TYPE_NOT_SUPPORTED),
    ({"message": message({"text": "weather"}), "configuration": {"acceptedOutputModes": ["image/png"]}},
     a2a_server.CONTENT_TYPE_NOT_SUPPORTED),
    ({"message": message({"text": "weather"}, metadata="x")}, a2a_server.INVALID_PARAMS),
    ({"message": message({"text": "weather"}), "metadata": ["x"]}, a2a_server.INVALID_PARAMS),
    ({"message": message({"text": "weather"}), "configuration": "x"}, a2a_server.INVALID_PARAMS),
    ({"message": message({"text": "weather"}), "configuration": {"acceptedOutputModes": "text/plain"}},
     a2a_server.INVALID_PARAMS),
    ({"message": message({"text": "weather"}), "configuration": {"acceptedOutputModes": [{}]}},
     a2a_server.INVALID_PARAMS),
])
def test_invalid_send_message(client, params, code):
    assert rpc(client, "SendMessage", params)["error"]["code"] == code


def test_accepted_output_modes_with_text(client):
    reply(send(client, {"text": "weather"}, params={"configuration": {"acceptedOutputModes": ["text/plain"]}}))


# Versions

def test_version_header_is_optional(client):
    reply(send(client, {"text": "weather"}, headers={}))


@pytest.mark.parametrize("version", ["1.0", "1.0.1"])
def test_supported_version(client, version):
    reply(send(client, {"text": "weather"}, headers={"A2A-Version": version}))


@pytest.mark.parametrize("version", ["0.3", "1", "1.7", "2.0", "x"])
def test_other_version_is_rejected(client, version):
    response = send(client, {"text": "weather"}, headers={"A2A-Version": version})
    assert response["error"]["code"] == a2a_server.VERSION_NOT_SUPPORTED


@pytest.mark.parametrize("query, headers, supported", [
    ("1.0", {}, True),
    ("0.3", {}, False),
    ("0.3", {"A2A-Version": "1.0"}, True),
])
def test_version_as_query_parameter(client, query, headers, supported):
    body = {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": message({"text": "weather"})}}
    response = client.post("/a2a", params={"A2A-Version": query}, json=body, headers=headers).json()
    if supported:
        reply(response)
    else:
        assert response["error"]["code"] == a2a_server.VERSION_NOT_SUPPORTED


# Other methods

@pytest.mark.parametrize("method, params, code", [
    ("GetTask", {"id": "task-1"}, a2a_server.TASK_NOT_FOUND),
    ("CancelTask", {"id": "task-1"}, a2a_server.TASK_NOT_FOUND),
    ("SubscribeToTask", {"id": "task-1"}, a2a_server.TASK_NOT_FOUND),
    ("CreateTaskPushNotificationConfig", {"taskId": "task-1", "url": "https://example.test"},
     a2a_server.PUSH_NOTIFICATION_NOT_SUPPORTED),
    ("GetExtendedAgentCard", {}, a2a_server.EXTENDED_AGENT_CARD_NOT_CONFIGURED),
    ("message/send", {}, a2a_server.METHOD_NOT_FOUND),
])
def test_unsupported_methods(client, method, params, code):
    response = rpc(client, method, params, request_id=7)
    assert response["error"]["code"] == code
    assert response["id"] == 7


def test_streaming_answers_with_one_event(client):
    body = {"jsonrpc": "2.0", "id": "s-1", "method": "SendStreamingMessage",
            "params": {"message": message({"text": "Open a fortune cookie"}, contextId="ctx-7")}}
    r = client.post("/a2a", json=body, headers=HEADERS)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [line for line in r.text.split("\n\n") if line]
    assert len(events) == 1 and events[0].startswith("data: ")
    event = json.loads(events[0][len("data: "):])
    assert event["jsonrpc"] == "2.0" and event["id"] == "s-1"
    answer = event["result"]["message"]
    assert answer["metadata"]["skillId"] == "fortune_get_fortune_cookie"
    assert answer["contextId"] == "ctx-7"


def test_streaming_error_is_plain_json(client):
    response = rpc(client, "SendStreamingMessage", {"message": message({"text": "hi"}, role="ROLE_AGENT")})
    assert response["error"]["code"] == a2a_server.INVALID_PARAMS


def test_internal_error_hides_details(client, monkeypatch):
    async def fail(*args):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(a2a_server, "send_message", fail)
    response = send(client, {"text": "weather"})
    assert response["error"] == {"code": a2a_server.INTERNAL_ERROR, "message": "Internal error"}


def test_list_tasks_is_empty(client):
    assert rpc(client, "ListTasks")["result"]["tasks"] == []


def test_parse_error(client):
    r = client.post("/a2a", content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 200
    assert r.json()["error"]["code"] == a2a_server.PARSE_ERROR


@pytest.mark.parametrize("body", [{"id": 1, "method": "SendMessage"}, {"jsonrpc": "2.0", "id": 1}, []])
def test_invalid_request(client, body):
    assert client.post("/a2a", json=body).json()["error"]["code"] == a2a_server.INVALID_REQUEST
