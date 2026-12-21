"""A scripted stand-in for the model: it replays replies and records what it was sent."""

import json

from agent.llm import Message, Reply, ToolCall, ToolSpec
from agent.usage import Usage


def call(name, call_id=None, **arguments):
    return ToolCall(id=call_id or f"call_{name}", name=name, arguments=arguments, raw_arguments=json.dumps(arguments))


def says(*tool_calls, content=None, tokens=(100, 10)):
    return Reply(content=content, tool_calls=tuple(tool_calls), usage=Usage(tokens[0], tokens[1]))


class FakeClient:
    model = "fake-model"

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests: list[tuple[list[Message], list[ToolSpec]]] = []

    def complete(self, messages, tools):
        self.requests.append((list(messages), list(tools)))
        if not self.replies:
            raise AssertionError("the loop asked the model for more replies than the test scripted")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def last_tool_results(self):
        """The tool messages the model would see on its next turn."""
        messages = self.requests[-1][0]
        return [json.loads(m.content) for m in messages if m.role == "tool"]
