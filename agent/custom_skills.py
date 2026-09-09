"""Turns DB-defined custom skills and custom agents/handoffs (Agent Studio Phase 2, created in the
console) into real LiveKit tools at call time, using RawFunctionTool so the parameter schema is
entirely data-driven — no Python code is written per skill.

A custom skill is a webhook: when the caller's request makes the LLM call it, this module POSTs
the arguments as JSON to the configured URL (with optional HTTP Basic or Bearer auth) and returns
the response text as the tool result. A custom agent is a prompt plus a set of these skills and
handoffs, instantiated the same way the built-in agents are.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import socket
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import urlparse

from livekit.agents import RunContext, function_tool
from livekit.agents.llm import ToolError

import store

WEBHOOK_TIMEOUT_SECONDS = 8
MAX_RESPONSE_BYTES = 4000


class WebhookBlocked(Exception):
    pass


def _assert_public_host(url: str) -> None:
    """Basic SSRF guard: refuse to call a webhook whose host resolves to a private, loopback,
    link-local, or otherwise non-public address. Not exhaustive (no protection against DNS
    rebinding between this check and the actual request), but blocks the obvious case of a custom
    skill pointed at localhost or an internal service."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise WebhookBlocked(f"unsupported scheme: {parsed.scheme!r}")
    host = parsed.hostname
    if not host:
        raise WebhookBlocked("webhook URL has no host")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise WebhookBlocked(f"could not resolve webhook host: {e}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise WebhookBlocked(f"webhook host resolves to a non-public address ({ip})")


def _call_webhook(skill: dict, args: dict[str, Any]) -> str:
    _assert_public_host(skill["webhook_url"])
    body = json.dumps(args).encode("utf-8")
    req = urllib.request.Request(skill["webhook_url"], data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    if skill["auth_type"] == "basic" and skill.get("auth_username"):
        token = base64.b64encode(f"{skill['auth_username']}:{skill.get('auth_password') or ''}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    elif skill["auth_type"] == "bearer" and skill.get("auth_token"):
        req.add_header("Authorization", f"Bearer {skill['auth_token']}")
    try:
        with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT_SECONDS) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise ToolError(
            f"The {skill['name']} integration returned an error (HTTP {e.code}). Apologise and offer a callback."
        ) from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise ToolError(
            f"The {skill['name']} integration is unreachable right now. Apologise and offer a callback."
        ) from e
    text = raw[:MAX_RESPONSE_BYTES].decode("utf-8", errors="replace")
    if len(raw) > MAX_RESPONSE_BYTES:
        text += " …(truncated)"
    return text or "(empty response)"


def _skill_schema(skill: dict) -> dict:
    params = json.loads(skill["params"])
    properties = {p["name"]: {"type": "string", "description": p.get("description", "")} for p in params}
    required = [p["name"] for p in params if p.get("required")]
    return {
        "name": skill["name"],
        "description": skill["description"],
        "parameters": {"type": "object", "properties": properties, "required": required},
    }


def _build_skill_tool(skill: dict, conversation_id: str):
    async def _invoke(raw_arguments: dict) -> str:
        try:
            result = _call_webhook(skill, raw_arguments)
        except WebhookBlocked as e:
            store.add_action(conversation_id, skill["name"], raw_arguments, "error", f"blocked: {e}")
            raise ToolError(
                "This integration is misconfigured and can't be reached. Apologise and offer a callback."
            ) from e
        store.add_action(conversation_id, skill["name"], raw_arguments, "ok", result[:200])
        return result

    return function_tool(_invoke, raw_schema=_skill_schema(skill))


def _build_handoff_tool(
    handoff: dict,
    conversation_id: str,
    display_name: Callable[[str], str],
    resolve_agent: Callable[[str, Any], Any],
):
    to_id = handoff["to_agent_id"]
    name = f"handoff_to_{to_id}"
    schema = {
        "name": name,
        "description": f"Hand this call off to the {display_name(to_id)}. Use this when: {handoff['condition']}",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }

    async def _invoke(ctx: RunContext, raw_arguments: dict):
        store.add_action(conversation_id, name, {}, "ok", f"Handed off to {to_id}")
        current_chat_ctx = ctx.session.current_agent.chat_ctx if ctx.session.current_agent else None
        return resolve_agent(to_id, current_chat_ctx), "One moment, let me get you connected."

    return function_tool(_invoke, raw_schema=schema)


def build_dynamic_tools(
    agent_id: str,
    conversation_id: str,
    display_name: Callable[[str], str],
    resolve_agent: Callable[[str, Any], Any],
) -> list:
    """Extra tools an agent gets from Agent Studio config: webhook skills linked to it, plus
    handoffs to other agents (built-in or custom) wired up in the console."""
    tools = [_build_skill_tool(s, conversation_id) for s in store.list_skills_for_agent(agent_id, include_secrets=True)]
    tools += [
        _build_handoff_tool(h, conversation_id, display_name, resolve_agent)
        for h in store.list_handoffs_from_agent(agent_id)
    ]
    return tools
