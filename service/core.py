"""Run the agent on one visitor's question and report what happens, as events.

Nothing here knows about HTTP. `ask` takes a question and an `emit(event, data)` callback
and calls it for every step, then for the answer or an error, then for the usage.

The loop is not changed (ADR 0005). It is observed from outside:
- `ReportingToolBox` reports each tool call as it returns;
- `DeadlineClient` stops asking the model once the request has run too long.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.guard import Warehouse
from agent.llm import LLMClient, LLMError, Message, Reply, ToolSpec
from agent.loop import MAX_TOOL_CALLS, RunResult, run_agent
from agent.prompts import build_system_prompt
from agent.steps import MAX_ROWS_SHOWN, shorten, step_summary
from agent.tools import ToolBox, ToolOutcome, to_json_value

Emit = Callable[[str, dict[str, Any]], None]

MAX_ANSWER_CHARS = 4000

# Messages a visitor may see. Nothing from the provider, the file system or a traceback goes out.
ERRORS = {
    "empty": "Type a question first.",
    "too_long": "That question is too long. Keep it under {limit} characters.",
    "deadline": "The agent ran out of time on this question. Try a narrower one.",
    "model_unavailable": "The model could not be reached. Try again in a moment.",
    "internal": "Something went wrong on our side. The question was not answered.",
}


@dataclass(frozen=True)
class Settings:
    """What one request may use. The defaults are the spec's (docs/specs/live-demo.md §4.1)."""

    db_path: Path
    card: dict[str, Any]
    max_question_chars: int = 300
    token_budget: int = 60_000
    deadline_seconds: float = 60.0
    max_tool_calls: int = MAX_TOOL_CALLS
    # Variant D, the configuration that was evaluated for the demo: domain notes on,
    # no describe_table, the full schema in the prompt.
    domain_notes: bool = True
    describe_table: bool = False


class ReportingToolBox(ToolBox):
    """A toolbox that tells someone about each call after it ran. The call itself is untouched."""

    def __init__(self, *args: Any, emit: Emit, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._emit = emit

    def call(self, name: str, arguments: dict[str, Any] | None) -> ToolOutcome:
        outcome = super().call(name, arguments)
        self._emit("step", step_summary(name, arguments, outcome.content, outcome.error))
        return outcome


class DeadlineClient:
    """Passes calls to the real client until the deadline, then fails like an unreachable model.

    The loop already knows how to stop on LLMError, so no new stop condition is needed in it.
    A call that is in flight when the deadline passes is not interrupted; the real client's
    own timeout bounds it.
    """

    def __init__(self, client: LLMClient, *, deadline: float, clock: Callable[[], float]) -> None:
        self._client = client
        self._deadline = deadline
        self._clock = clock
        self.model = client.model
        self.expired = False

    def complete(self, messages: list[Message], tools: list[ToolSpec]) -> Reply:
        if self._clock() >= self._deadline:
            self.expired = True
            raise LLMError("deadline")
        return self._client.complete(messages, tools)


def check_question(raw: object, limit: int) -> tuple[str | None, str | None]:
    """The question, cleaned, or the code of the reason it is refused."""
    if not isinstance(raw, str) or not raw.strip():
        return None, "empty"
    question = " ".join(raw.split())  # one line: no layout tricks in what the model reads
    if len(question) > limit:
        return None, "too_long"
    return question, None


def error_event(code: str, **values: Any) -> dict[str, Any]:
    return {"code": code, "message": ERRORS[code].format(**values)}


def ask(
    raw_question: object,
    *,
    client: LLMClient,
    settings: Settings,
    emit: Emit,
    clock: Callable[[], float] = time.monotonic,
) -> RunResult | None:
    """Answer one question, emitting `step`* then `answer` or `error`, then `usage`. Never raises to the caller."""
    question, refused = check_question(raw_question, settings.max_question_chars)
    if refused:
        emit("error", error_event(refused, limit=settings.max_question_chars))
        return None
    try:
        guarded = DeadlineClient(client, deadline=clock() + settings.deadline_seconds, clock=clock)
        with Warehouse(settings.db_path) as warehouse:
            toolbox = ReportingToolBox(warehouse, settings.card, describe=settings.describe_table, emit=emit)
            system_prompt = build_system_prompt(
                settings.card,
                domain_notes=settings.domain_notes,
                detail="keys" if settings.describe_table else "full",
                max_rows=warehouse.max_rows,
            )
            run = run_agent(
                question,
                client=guarded,
                toolbox=toolbox,
                system_prompt=system_prompt,
                max_tool_calls=settings.max_tool_calls,
                token_budget=settings.token_budget,
            )
    except Exception:  # noqa: BLE001 - a visitor must never see what went wrong inside
        emit("error", error_event("internal"))
        return None

    if run.stop_reason == "llm_error":
        # The loop's own text for this case quotes the provider's error. Do not pass it on.
        emit("error", error_event("deadline" if guarded.expired else "model_unavailable"))
    else:
        emit("answer", answer_event(run))
    emit(
        "usage",
        {
            "model": run.model,
            "tool_calls": run.tool_calls,
            "input_tokens": run.usage.input_tokens,
            "output_tokens": run.usage.output_tokens,
            "seconds": round(run.seconds, 1),
        },
    )
    return run


def answer_event(run: RunResult) -> dict[str, Any]:
    answer = run.answer
    event: dict[str, Any] = {
        "stop_reason": run.stop_reason,
        "text": shorten(answer.text if answer else "", MAX_ANSWER_CHARS),
        "sql": answer.sql if answer else None,
        "assumptions": list(answer.assumptions) if answer else [],
        "cannot_answer": answer.cannot_answer if answer else True,
    }
    if run.result is not None:
        event["columns"] = list(run.result.columns)
        event["rows"] = [[to_json_value(v) for v in row] for row in run.result.rows[:MAX_ROWS_SHOWN]]
        event["row_count"] = run.result.row_count
    return event
