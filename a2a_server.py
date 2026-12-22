"""A2A protocol 1.0 over JSON-RPC, at /a2a.

A minimal, stateless A2A server in front of the platform's tools:

* SendMessage answers with a Message (never a Task). The words of the text
  parts pick the skill (see SKILL_HINTS in a2a_card.py), or metadata.skillId
  names it directly. Data parts are passed to the tool as arguments, and enum
  values found in the text fill the tool's enum arguments.
* SendStreamingMessage gives the same answer as a stream of one event
  (text/event-stream, the event's data is the JSON-RPC response).
* No tasks, no push notifications: those methods answer with the matching
  A2A error.

The A2A-Version comes from the header or, without one, from the query
parameter of the same name. A request without a version is served as 1.0 (the
spec reads it as 0.3, which this server does not speak); any other
Major.Minor than 1.0 gets VersionNotSupportedError.

Spec: https://a2a-protocol.org/latest/specification/
Error codes and method names as in the reference SDK (a2aproject/a2a-python).
"""

import logging
import re
import uuid
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import a2a_card

logger = logging.getLogger(__name__)

VERSION_PARAMETER = "A2A-Version"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
TASK_NOT_FOUND = -32001
PUSH_NOTIFICATION_NOT_SUPPORTED = -32003
CONTENT_TYPE_NOT_SUPPORTED = -32005
EXTENDED_AGENT_CARD_NOT_CONFIGURED = -32007
VERSION_NOT_SUPPORTED = -32009

TASK_METHODS = {"GetTask", "CancelTask", "SubscribeToTask"}
PUSH_METHODS = {"CreateTaskPushNotificationConfig", "GetTaskPushNotificationConfig",
                "ListTaskPushNotificationConfigs", "DeleteTaskPushNotificationConfig"}
OUTPUT_MODES = {"text/plain", "text/*", "*/*"}


def is_stream(body: Any, response: Dict[str, Any]) -> bool:
    """Whether a response goes out as a one-event SSE stream. Errors never do."""
    return isinstance(body, dict) and body.get("method") == "SendStreamingMessage" and "result" in response


def error(request_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _result(request_id: Any, value: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": value}


def _words(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def route(text: str, services: Iterable[Any]) -> Optional[Tuple[str, Any, Dict[str, Any]]]:
    """Pick the tool for a text: a skill id or tool name in it, else the most keyword hits."""
    tools = list(a2a_card.active_tools(services))
    lowered = text.lower()
    for skill_id, service, tool in tools:
        if skill_id.lower() in lowered or tool["name"].lower() in lowered:
            return skill_id, service, tool

    words = set(_words(text))
    best, best_hits = None, 0
    for entry in tools:
        hits = len(words & set(a2a_card.keywords(entry[1].name)))
        if hits > best_hits:
            best, best_hits = entry, hits
    return best


def arguments_from_text(text: str, tool: Dict[str, Any]) -> Dict[str, Any]:
    """Fill the tool's enum string arguments with the first enum value the text names."""
    words = _words(text)
    arguments = {}
    for name, schema in tool.get("inputSchema", {}).get("properties", {}).items():
        values = schema.get("enum")
        if schema.get("type") != "string" or not values:
            continue
        match = next((word for word in words if word in values), None)
        if match:
            arguments[name] = match
    return arguments


def _missing(tool: Dict[str, Any], arguments: Dict[str, Any]) -> List[str]:
    """Describe required arguments that are still missing."""
    schema = tool.get("inputSchema", {})
    missing = []
    for name in schema.get("required", []):
        if name not in arguments:
            values = schema.get("properties", {}).get(name, {}).get("enum")
            missing.append(f"{name} (one of: {', '.join(values)})" if values else name)
    return missing


def _help(services: Iterable[Any]) -> str:
    lines = ["I couldn't tell which skill you mean. Mention one of these, or set metadata.skillId:"]
    for skill_id, service, tool in a2a_card.active_tools(services):
        example = a2a_card.SKILL_HINTS.get(service.name, {}).get("examples", [None])[0]
        line = f"- {skill_id}: {tool['description']}"
        lines.append(f"{line} (e.g. \"{example}\")" if example else line)
    return "\n".join(lines)


def _reply(message: Dict[str, Any], text: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    reply = {
        "messageId": str(uuid.uuid4()),
        "contextId": message.get("contextId") or str(uuid.uuid4()),
        "role": "ROLE_AGENT",
        "parts": [{"text": text}],
    }
    if metadata:
        reply["metadata"] = metadata
    return {"message": reply}


def requested_version(headers: Mapping[str, str], query: Mapping[str, str]) -> Optional[str]:
    """The A2A-Version of a request: the header, else the query parameter."""
    return headers.get(VERSION_PARAMETER) or query.get(VERSION_PARAMETER)


def _is_supported(version: str) -> bool:
    """Whether Major.Minor of a version matches; a patch number is ignored."""
    return version.strip().split(".")[:2] == a2a_card.A2A_VERSION.split(".")


def _check_message(params: Any) -> Optional[str]:
    """Why a SendMessage request is invalid, or None."""
    if not isinstance(params, dict) or not isinstance(params.get("message"), dict):
        return "params.message is required"
    message = params["message"]
    for name, value in (("message.metadata", message.get("metadata")),
                        ("params.metadata", params.get("metadata")),
                        ("params.configuration", params.get("configuration"))):
        if value is not None and not isinstance(value, dict):
            return f"{name} must be an object"
    modes = (params.get("configuration") or {}).get("acceptedOutputModes")
    if modes is not None and not (isinstance(modes, list) and all(isinstance(m, str) for m in modes)):
        return "configuration.acceptedOutputModes must be a list of strings"
    if not isinstance(message.get("messageId"), str) or not message["messageId"]:
        return "message.messageId is required"
    if message.get("role") != "ROLE_USER":
        return "message.role must be ROLE_USER"
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts or not all(isinstance(p, dict) for p in parts):
        return "message.parts must be a non-empty list of parts"
    return None


async def send_message(request_id: Any, params: Any, services: List[Any]) -> Dict[str, Any]:
    """SendMessage: run the tool the message asks for and answer with its text."""
    problem = _check_message(params)
    if problem:
        return error(request_id, INVALID_PARAMS, problem)
    message = params["message"]

    if message.get("taskId"):
        return error(request_id, TASK_NOT_FOUND, f"Task not found: {message['taskId']} (this agent keeps no tasks)")

    accepted = (params.get("configuration") or {}).get("acceptedOutputModes")
    if accepted and not OUTPUT_MODES & set(accepted):
        return error(request_id, CONTENT_TYPE_NOT_SUPPORTED, "This agent answers in text/plain only")

    texts = [p["text"] for p in message["parts"] if isinstance(p.get("text"), str)]
    data = [p["data"] for p in message["parts"] if isinstance(p.get("data"), dict)]
    if not texts and not data:
        return error(request_id, CONTENT_TYPE_NOT_SUPPORTED, "Send text parts or data parts (JSON objects)")
    text = "\n".join(texts)

    skill_id = (message.get("metadata") or {}).get("skillId") or (params.get("metadata") or {}).get("skillId")
    if skill_id:
        chosen = next((t for t in a2a_card.active_tools(services) if t[0] == skill_id), None)
        if chosen is None:
            ids = [t[0] for t in a2a_card.active_tools(services)]
            return error(request_id, INVALID_PARAMS, f"Unknown skillId: {skill_id}. Skills: {', '.join(ids)}")
    else:
        chosen = route(text, services)
        if chosen is None:
            return _result(request_id, _reply(message, _help(services)))

    skill_id, service, tool = chosen
    arguments = arguments_from_text(text, tool)
    for part in data:
        arguments.update(part)

    missing = _missing(tool, arguments)
    if missing:
        text = f"{skill_id} needs: {'; '.join(missing)}. Name it in your message or send it in a data part."
        return _result(request_id, _reply(message, text, {"skillId": skill_id}))

    logger.info(f"A2A - SendMessage -> {skill_id} {arguments}")
    result = await service.handle_request(tool["name"], arguments)
    answer = "\n".join(c["text"] for c in result.content if c.get("type") == "text")
    metadata = {"skillId": skill_id, **({"isError": True} if result.is_error else {})}
    return _result(request_id, _reply(message, answer, metadata))


async def handle(body: Any, version: Optional[str], services: List[Any]) -> Dict[str, Any]:
    """Answer one A2A JSON-RPC request; version is its A2A-Version, if it has one."""
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
        request_id = body.get("id") if isinstance(body, dict) else None
        return error(request_id, INVALID_REQUEST, "Invalid JSON-RPC 2.0 request")

    request_id = body.get("id")
    method = body["method"]
    params = body.get("params", {})

    if version and not _is_supported(version):
        return error(request_id, VERSION_NOT_SUPPORTED,
                     f"A2A version '{version}' is not supported. Supported: {a2a_card.A2A_VERSION}")

    try:
        if method in ("SendMessage", "SendStreamingMessage"):
            return await send_message(request_id, params, services)
        if method in TASK_METHODS:
            task_id = params.get("id") if isinstance(params, dict) else None
            return error(request_id, TASK_NOT_FOUND, f"Task not found: {task_id} (this agent keeps no tasks)")
        if method == "ListTasks":
            return _result(request_id, {"tasks": [], "nextPageToken": "", "pageSize": 0, "totalSize": 0})
        if method in PUSH_METHODS:
            return error(request_id, PUSH_NOTIFICATION_NOT_SUPPORTED, "Push notifications are not supported")
        if method == "GetExtendedAgentCard":
            return error(request_id, EXTENDED_AGENT_CARD_NOT_CONFIGURED, "There is no extended agent card")
        return error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}")
    except Exception as e:
        logger.error(f"A2A - {method} failed: {e}", exc_info=True)
        return error(request_id, INTERNAL_ERROR, "Internal error")
