"""The OpenAI-compatible client against a mock HTTP transport. No network."""

import json

import httpx
import pytest

from agent.llm import LLMError, Message, OpenAICompatClient, ToolCall, ToolSpec

TOOL = ToolSpec("run_sql", "Run SQL.", {"type": "object", "properties": {"sql": {"type": "string"}}})


def reply_json(message, usage=None, finish_reason="stop"):
    body = {"choices": [{"message": message, "finish_reason": finish_reason}]}
    if usage is not None:
        body["usage"] = usage
    return body


def make_client(handler, **kwargs):
    seen = []
    sleeps = []

    def wrapped(request):
        seen.append(request)
        return handler(request, len(seen))

    client = OpenAICompatClient(
        base_url="https://llm.test/v1/",
        api_key="test-key",
        model="some-model",
        transport=httpx.MockTransport(wrapped),
        sleep=sleeps.append,
        **kwargs,
    )
    return client, seen, sleeps


def test_request_shape():
    client, seen, _ = make_client(
        lambda request, n: httpx.Response(200, json=reply_json({"role": "assistant", "content": "hi"})),
        extra_body={"temperature": 0},
    )
    earlier = ToolCall(id="c1", name="run_sql", arguments={"sql": "select 1"}, raw_arguments='{"sql": "select 1"}')
    client.complete(
        [
            Message("system", "SYS"),
            Message("user", "Q"),
            Message("assistant", None, tool_calls=(earlier,)),
            Message("tool", '{"rows":[[1]]}', tool_call_id="c1"),
        ],
        [TOOL],
    )
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://llm.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer test-key"
    body = json.loads(request.content)
    assert body["model"] == "some-model"
    assert body["temperature"] == 0
    assert body["tools"] == [
        {"type": "function", "function": {"name": "run_sql", "description": "Run SQL.", "parameters": TOOL.parameters}}
    ]
    assert body["messages"] == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "Q"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "run_sql", "arguments": '{"sql": "select 1"}'}}],
        },
        {"role": "tool", "content": '{"rows":[[1]]}', "tool_call_id": "c1"},
    ]


def test_no_tools_key_when_there_are_no_tools():
    client, seen, _ = make_client(lambda r, n: httpx.Response(200, json=reply_json({"content": "hi"})))
    client.complete([Message("user", "Q")], [])
    assert "tools" not in json.loads(seen[0].content)


def test_tool_calls_and_usage_are_parsed():
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "run_sql", "arguments": '{"sql": "select 1"}'}},
            {"id": "c2", "type": "function", "function": {"name": "list_tables", "arguments": ""}},
        ],
    }
    usage = {"prompt_tokens": 1200, "completion_tokens": 40, "prompt_tokens_details": {"cached_tokens": 1000}}
    client, _, _ = make_client(lambda r, n: httpx.Response(200, json=reply_json(message, usage, "tool_calls")))
    reply = client.complete([Message("user", "Q")], [TOOL])
    assert reply.content is None
    assert reply.finish_reason == "tool_calls"
    assert [(c.id, c.name, c.arguments) for c in reply.tool_calls] == [
        ("c1", "run_sql", {"sql": "select 1"}),
        ("c2", "list_tables", {}),
    ]
    assert (reply.usage.input_tokens, reply.usage.output_tokens, reply.usage.cached_tokens) == (1200, 40, 1000)
    assert reply.as_message().role == "assistant"


@pytest.mark.parametrize("raw", ["{sql: select 1", "[1, 2]", '"just a string"'])
def test_arguments_that_are_not_a_json_object_become_none(raw):
    message = {"tool_calls": [{"id": "c1", "function": {"name": "run_sql", "arguments": raw}}]}
    client, _, _ = make_client(lambda r, n: httpx.Response(200, json=reply_json(message)))
    call = client.complete([Message("user", "Q")], [TOOL]).tool_calls[0]
    assert call.arguments is None
    assert call.raw_arguments == raw


def test_arguments_sent_as_an_object_are_accepted():
    message = {"tool_calls": [{"function": {"name": "run_sql", "arguments": {"sql": "select 1"}}}]}
    client, _, _ = make_client(lambda r, n: httpx.Response(200, json=reply_json(message)))
    call = client.complete([Message("user", "Q")], [TOOL]).tool_calls[0]
    assert call.arguments == {"sql": "select 1"}
    assert call.id == "call_0"  # a missing id gets a stand-in


@pytest.mark.parametrize("usage", [None, {}, {"prompt_tokens": None}, {"prompt_tokens": 5, "prompt_tokens_details": None}])
def test_missing_usage_fields_are_zero(usage):
    client, _, _ = make_client(lambda r, n: httpx.Response(200, json=reply_json({"content": "hi"}, usage)))
    reply = client.complete([Message("user", "Q")], [])
    assert reply.usage.output_tokens == 0 and reply.usage.cached_tokens == 0


def test_retries_on_429_and_honours_retry_after():
    def handler(request, n):
        if n == 1:
            return httpx.Response(429, headers={"retry-after": "7"}, text="slow down")
        if n == 2:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json=reply_json({"content": "ok"}))

    client, seen, sleeps = make_client(handler)
    assert client.complete([Message("user", "Q")], []).content == "ok"
    assert len(seen) == 3
    assert sleeps == [7.0, 2.0]  # Retry-After, then exponential backoff


def test_retries_on_connection_errors():
    def handler(request, n):
        if n == 1:
            raise httpx.ConnectError("no route")
        return httpx.Response(200, json=reply_json({"content": "ok"}))

    client, seen, sleeps = make_client(handler)
    assert client.complete([Message("user", "Q")], []).content == "ok"
    assert sleeps == [1.0]


def test_gives_up_after_the_retry_limit():
    client, seen, sleeps = make_client(lambda r, n: httpx.Response(500, text="boom"), max_retries=2)
    with pytest.raises(LLMError, match="Gave up after 3 attempts.*HTTP 500"):
        client.complete([Message("user", "Q")], [])
    assert len(seen) == 3 and sleeps == [1.0, 2.0]


@pytest.mark.parametrize("status", [400, 401, 404])
def test_client_errors_are_not_retried(status):
    client, seen, _ = make_client(lambda r, n: httpx.Response(status, text="bad request body"))
    with pytest.raises(LLMError, match=f"HTTP {status}"):
        client.complete([Message("user", "Q")], [])
    assert len(seen) == 1


def test_errors_never_contain_the_key():
    client, _, _ = make_client(lambda r, n: httpx.Response(401, text="invalid api key"))
    with pytest.raises(LLMError) as excinfo:
        client.complete([Message("user", "Q")], [])
    assert "test-key" not in str(excinfo.value)


@pytest.mark.parametrize("body", [{}, {"choices": []}, {"choices": [{}]}])
def test_unexpected_shape_is_an_error(body):
    client, _, _ = make_client(lambda r, n: httpx.Response(200, json=body))
    with pytest.raises(LLMError, match="Unexpected response shape"):
        client.complete([Message("user", "Q")], [])


def test_non_json_body_is_an_error():
    client, _, _ = make_client(lambda r, n: httpx.Response(200, text="<html>gateway</html>"))
    with pytest.raises(LLMError, match="did not return JSON"):
        client.complete([Message("user", "Q")], [])


def test_from_env():
    env = {"LLM_BASE_URL": "https://llm.test/v1", "LLM_API_KEY": "k", "LLM_MODEL": "m", "LLM_TEMPERATURE": "0"}
    client = OpenAICompatClient.from_env(env)
    assert client.model == "m"
    assert client.extra_body == {"temperature": 0.0}
    assert OpenAICompatClient.from_env({**env, "LLM_TEMPERATURE": ""}).extra_body == {}


def test_from_env_names_what_is_missing():
    with pytest.raises(LLMError, match="LLM_API_KEY, LLM_MODEL"):
        OpenAICompatClient.from_env({"LLM_BASE_URL": "https://llm.test/v1"})
