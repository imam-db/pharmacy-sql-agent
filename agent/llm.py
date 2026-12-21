"""The LLM interface the loop depends on, and one client for it (ADR 0003).

The loop only knows `LLMClient` and the plain data classes here. `OpenAICompatClient`
speaks the Chat Completions format that most providers and gateways offer, over HTTP,
configured by three environment variables. Nothing here imports a vendor SDK.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from agent.usage import Usage


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema of the arguments


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None  # None: the model sent arguments that are not a JSON object
    raw_arguments: str = ""


@dataclass(frozen=True)
class Message:
    role: str  # system | user | assistant | tool
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()  # assistant only
    tool_call_id: str | None = None  # tool only


@dataclass(frozen=True)
class Reply:
    content: str | None
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage = field(default_factory=Usage)
    finish_reason: str | None = None

    def as_message(self) -> Message:
        return Message(role="assistant", content=self.content, tool_calls=self.tool_calls)


class LLMClient(Protocol):
    model: str

    def complete(self, messages: list[Message], tools: list[ToolSpec]) -> Reply: ...


class LLMError(RuntimeError):
    """The provider could not be reached or answered with something unusable."""


RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})


class OpenAICompatClient:
    """Chat Completions over HTTP: POST {base_url}/chat/completions."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 120.0,
        max_retries: int = 3,
        extra_body: dict[str, Any] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        self.model = model
        self.max_retries = max_retries
        self.extra_body = dict(extra_body or {})
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, **kwargs: Any) -> OpenAICompatClient:
        env = os.environ if env is None else env
        missing = [name for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL") if not env.get(name)]
        if missing:
            raise LLMError(
                "Missing environment variables: " + ", ".join(missing) + ". "
                "Set LLM_BASE_URL (for example https://host/v1), LLM_API_KEY and LLM_MODEL; see .env.example."
            )
        extra: dict[str, Any] = {}
        if env.get("LLM_TEMPERATURE"):
            extra["temperature"] = float(env["LLM_TEMPERATURE"])
        return cls(
            base_url=env["LLM_BASE_URL"],
            api_key=env["LLM_API_KEY"],
            model=env["LLM_MODEL"],
            extra_body=extra,
            **kwargs,
        )

    def close(self) -> None:
        self._http.close()

    def complete(self, messages: list[Message], tools: list[ToolSpec]) -> Reply:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [_message_to_wire(message) for message in messages],
            **self.extra_body,
        }
        if tools:
            body["tools"] = [_tool_to_wire(tool) for tool in tools]
        return _reply_from_wire(self._post(body))

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        last = "no attempt made"
        delay: float | None = None  # set by a Retry-After header, otherwise exponential backoff
        for attempt in range(self.max_retries + 1):
            if attempt:
                self._sleep(min(2.0 ** (attempt - 1), 30.0) if delay is None else delay)
            delay = None
            try:
                response = self._http.post("chat/completions", json=body)
            except httpx.HTTPError as exc:
                last = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code in RETRY_STATUS:
                last = f"HTTP {response.status_code}: {response.text[:300]}"
                delay = _retry_after(response)
                continue
            if response.status_code >= 400:
                # Bad request, bad key, unknown model: retrying will not help.
                raise LLMError(f"HTTP {response.status_code}: {response.text[:500]}")
            try:
                return response.json()
            except ValueError as exc:
                raise LLMError(f"The provider did not return JSON: {response.text[:300]}") from exc
        raise LLMError(f"Gave up after {self.max_retries + 1} attempts. Last error: {last}")


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return min(float(response.headers["retry-after"]), 60.0)
    except (KeyError, ValueError):
        return None


def _tool_to_wire(tool: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": tool.name, "description": tool.description, "parameters": tool.parameters},
    }


def _message_to_wire(message: Message) -> dict[str, Any]:
    wire: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        wire["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": call.raw_arguments or json.dumps(call.arguments or {}),
                },
            }
            for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        wire["tool_call_id"] = message.tool_call_id
    return wire


def _reply_from_wire(data: dict[str, Any]) -> Reply:
    try:
        choice = data["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"Unexpected response shape: {json.dumps(data)[:300]}") from exc

    calls = []
    for index, call in enumerate(message.get("tool_calls") or []):
        function = call.get("function") or {}
        raw = function.get("arguments") or ""
        calls.append(
            ToolCall(
                id=call.get("id") or f"call_{index}",
                name=function.get("name") or "",
                arguments=_parse_arguments(raw),
                raw_arguments=raw if isinstance(raw, str) else json.dumps(raw),
            )
        )
    return Reply(
        content=message.get("content") or None,
        tool_calls=tuple(calls),
        usage=_usage_from_wire(data.get("usage")),
        finish_reason=choice.get("finish_reason"),
    )


def _parse_arguments(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):  # some providers send an object instead of a JSON string
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _usage_from_wire(usage: Any) -> Usage:
    """Providers differ here: any field may be missing, and so may the whole object."""
    if not isinstance(usage, dict):
        return Usage()
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    return Usage(
        input_tokens=int(usage.get("prompt_tokens") or 0),
        output_tokens=int(usage.get("completion_tokens") or 0),
        cached_tokens=int(cached or 0),
    )
