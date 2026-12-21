"""The agent loop: think, act, observe, until the model calls `answer` or a cap is hit.

    question -> [model -> tool calls -> results]* -> answer

There is no framework. The whole control flow is `run_agent` below:
- the model sees the system prompt, the question and everything that happened so far
  (the message list is its only memory, and it lasts one question)
- every tool call gets a result, including errors, so the model can correct itself
- the loop ends on a valid `answer`, on the tool-call cap, on the token budget,
  or when the model stops calling tools
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from agent.guard import GuardError, QueryError, QueryResult
from agent.llm import LLMClient, LLMError, Message, ToolCall
from agent.tools import ANSWER_TOOL, ToolBox, ToolOutcome, error_outcome
from agent.usage import Usage

MAX_TOOL_CALLS = 8
TOKEN_BUDGET = 150_000  # input + output tokens over the whole question

NUDGE = "Finish by calling the `answer` tool (with cannot_answer = true if the data is not in the warehouse)."


@dataclass(frozen=True)
class Answer:
    text: str
    sql: str | None = None
    assumptions: tuple[str, ...] = ()
    cannot_answer: bool = False


@dataclass(frozen=True)
class ToolStep:
    id: str
    name: str
    arguments: dict[str, Any] | None
    result: str
    error: str | None
    seconds: float


@dataclass(frozen=True)
class Turn:
    index: int
    content: str | None
    tool_steps: tuple[ToolStep, ...]
    usage: Usage
    seconds: float  # time waiting for the model


@dataclass
class RunResult:
    question: str
    model: str
    # answered | cannot_answer | step_cap | token_budget | no_answer | llm_error
    stop_reason: str = ""
    answer: Answer | None = None
    result: QueryResult | None = None  # rows of the answer's SQL
    turns: list[Turn] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    tool_calls: int = 0  # calls that were run; refused ones and `answer` do not count
    seconds: float = 0.0


def run_agent(
    question: str,
    *,
    client: LLMClient,
    toolbox: ToolBox,
    system_prompt: str,
    max_tool_calls: int = MAX_TOOL_CALLS,
    token_budget: int = TOKEN_BUDGET,
    clock=time.perf_counter,
) -> RunResult:
    run = RunResult(question=question, model=client.model)
    messages = [Message("system", system_prompt), Message("user", question)]
    tools = toolbox.specs()
    started = clock()
    nudged = False
    refused_for_cap = False
    max_turns = max_tool_calls + 4  # room for corrections of the answer itself, but not forever

    def stop(reason: str, answer: Answer) -> RunResult:
        run.stop_reason = reason
        run.answer = answer
        run.seconds = clock() - started
        return run

    while True:
        if run.usage.total_tokens >= token_budget:
            return stop("token_budget", _gave_up(f"the token budget of {token_budget} was used up"))
        if len(run.turns) >= max_turns:
            return stop("step_cap", _gave_up(f"no valid answer after {max_turns} turns"))

        asked = clock()
        try:
            reply = client.complete(messages, tools)
        except LLMError as exc:
            return stop("llm_error", _gave_up(f"the model could not be reached ({exc})"))
        waited = clock() - asked
        run.usage = run.usage + reply.usage
        messages.append(reply.as_message())

        if not reply.tool_calls:
            run.turns.append(Turn(len(run.turns), reply.content, (), reply.usage, waited))
            if nudged:
                # The model keeps talking instead of answering: take its text, flag the run.
                return stop("no_answer", Answer(text=reply.content or "", cannot_answer=True))
            nudged = True
            messages.append(Message("user", NUDGE))
            continue

        steps: list[ToolStep] = []
        final: Answer | None = None
        cap_hit_this_turn = False
        for call in reply.tool_calls:
            step_started = clock()
            if call.name == ANSWER_TOOL:
                if len(reply.tool_calls) > 1:
                    outcome = error_outcome(
                        "bad_arguments",
                        "Call `answer` alone, after you have seen the results of the other tools.",
                    )
                else:
                    final, run.result, outcome = _accept_answer(call, toolbox)
            elif run.tool_calls >= max_tool_calls:
                cap_hit_this_turn = True
                outcome = error_outcome(
                    "step_cap",
                    f"Tool call limit reached ({max_tool_calls}). Call `answer` now with what you have, "
                    "or with cannot_answer = true.",
                )
            else:
                run.tool_calls += 1
                outcome = toolbox.call(call.name, call.arguments)
            steps.append(
                ToolStep(call.id, call.name, call.arguments, outcome.content, outcome.error, clock() - step_started)
            )
            # Every tool call must get a result message, or the next request is invalid.
            messages.append(Message("tool", outcome.content, tool_call_id=call.id))

        run.turns.append(Turn(len(run.turns), reply.content, tuple(steps), reply.usage, waited))

        if final is not None:
            return stop("cannot_answer" if final.cannot_answer else "answered", final)
        if cap_hit_this_turn:
            if refused_for_cap:  # it was told once already
                return stop("step_cap", _gave_up(f"the limit of {max_tool_calls} tool calls was reached"))
            refused_for_cap = True


def _accept_answer(call: ToolCall, toolbox: ToolBox) -> tuple[Answer | None, QueryResult | None, ToolOutcome]:
    """Validate the final answer in code: the interface cannot rely on a vendor's schema enforcement."""
    args = call.arguments
    if args is None:
        return None, None, error_outcome("bad_arguments", "The arguments were not a JSON object. Send them again.")
    text = args.get("answer")
    if not isinstance(text, str) or not text.strip():
        return None, None, error_outcome("bad_arguments", "`answer` must be a non-empty string.")
    assumptions = args.get("assumptions") or []
    if not isinstance(assumptions, list) or not all(isinstance(item, str) for item in assumptions):
        return None, None, error_outcome("bad_arguments", "`assumptions` must be a list of strings.")
    done = ToolOutcome('{"ok":true}')

    if args.get("cannot_answer") is True:
        return Answer(text.strip(), None, tuple(assumptions), cannot_answer=True), None, done

    sql = args.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        return None, None, error_outcome(
            "bad_arguments",
            "`sql` is required: the single SELECT whose result is the answer. "
            "If the warehouse lacks the data, set cannot_answer to true instead.",
        )
    try:
        result = toolbox.warehouse.run(sql)
    except GuardError as exc:
        return None, None, error_outcome("rejected", f"The SQL in `answer` was refused: {exc}")
    except QueryError as exc:
        return None, None, error_outcome("failed", f"The SQL in `answer` does not run: {exc}")
    return Answer(text.strip(), sql.strip(), tuple(assumptions)), result, done


def _gave_up(why: str) -> Answer:
    return Answer(text=f"No answer: {why}.", cannot_answer=True)
