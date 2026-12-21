"""The loop, driven by a scripted model. No network."""

import json

import pytest

from agent.llm import LLMError, ToolCall
from agent.loop import run_agent
from agent.tools import ToolBox
from tests.fakes import FakeClient, call, says

GOOD_SQL = "select count(*) as branches from marts.dim_branch"


@pytest.fixture
def toolbox(warehouse, card):
    return ToolBox(warehouse, card)


def run(toolbox, replies, **kwargs):
    client = FakeClient(replies)
    result = run_agent("How many branches?", client=client, toolbox=toolbox, system_prompt="SYSTEM", **kwargs)
    return result, client


def test_think_act_observe_answer(toolbox):
    result, client = run(
        toolbox,
        [
            says(call("list_tables"), content="Let me look at the tables."),
            says(call("run_sql", sql=GOOD_SQL)),
            says(call("answer", answer="There are 2 branches.", sql=GOOD_SQL, assumptions=["all branches counted"])),
        ],
    )
    assert result.stop_reason == "answered"
    assert result.answer.text == "There are 2 branches."
    assert result.answer.sql == GOOD_SQL
    assert result.answer.assumptions == ("all branches counted",)
    assert result.answer.cannot_answer is False
    assert result.result.rows == [(2,)]
    assert result.tool_calls == 2  # `answer` is not counted
    assert len(result.turns) == 3
    assert result.usage.input_tokens == 300 and result.usage.output_tokens == 30

    # What the model was sent: the conversation grows by one assistant and one tool message per call.
    first, second, third = (messages for messages, _ in client.requests)
    assert [m.role for m in first] == ["system", "user"]
    assert first[0].content == "SYSTEM" and first[1].content == "How many branches?"
    assert [m.role for m in second] == ["system", "user", "assistant", "tool"]
    assert [m.role for m in third] == ["system", "user", "assistant", "tool", "assistant", "tool"]
    assert third[-1].tool_call_id == "call_run_sql"
    assert json.loads(third[-1].content)["rows"] == [[2]]
    assert [t.name for t in client.requests[0][1]] == ["list_tables", "describe_table", "run_sql", "answer"]


def test_sql_error_is_shown_to_the_model_which_corrects_itself(toolbox):
    result, client = run(
        toolbox,
        [
            says(call("run_sql", sql="select count(*) from marts.dim_branches")),
            says(call("run_sql", sql=GOOD_SQL)),
            says(call("answer", answer="2", sql=GOOD_SQL)),
        ],
    )
    assert result.stop_reason == "answered"
    first_step = result.turns[0].tool_steps[0]
    assert first_step.error == "failed"
    assert "dim_branches" in json.loads(first_step.result)["error"]
    assert result.turns[1].tool_steps[0].error is None
    # The second request carried the error back.
    assert "error" in json.loads(client.requests[1][0][-1].content)


def test_guard_rejection_is_shown_to_the_model(toolbox):
    result, _ = run(
        toolbox,
        [
            says(call("run_sql", sql="select * from raw.sale")),
            says(call("answer", answer="That data is not available.", cannot_answer=True)),
        ],
    )
    assert result.turns[0].tool_steps[0].error == "rejected"
    assert result.stop_reason == "cannot_answer"
    assert result.answer.cannot_answer is True
    assert result.answer.sql is None
    assert result.result is None


def test_parallel_tool_calls_each_get_a_result(toolbox):
    result, client = run(
        toolbox,
        [
            says(call("list_tables", call_id="a"), call("describe_table", call_id="b", table="dim_branch")),
            says(call("answer", answer="2", sql=GOOD_SQL)),
        ],
    )
    assert result.tool_calls == 2
    tool_messages = [m for m in client.requests[1][0] if m.role == "tool"]
    assert [m.tool_call_id for m in tool_messages] == ["a", "b"]


def test_answer_must_be_called_alone(toolbox):
    result, client = run(
        toolbox,
        [
            says(call("run_sql", call_id="q", sql=GOOD_SQL), call("answer", call_id="early", answer="2", sql=GOOD_SQL)),
            says(call("answer", answer="2", sql=GOOD_SQL)),
        ],
    )
    early = result.turns[0].tool_steps[1]
    assert early.error == "bad_arguments" and "alone" in early.result
    assert result.turns[0].tool_steps[0].error is None  # the query still ran
    assert result.stop_reason == "answered"
    assert len(client.requests) == 2


@pytest.mark.parametrize(
    ("arguments", "kind", "text"),
    [
        ({"answer": "2"}, "bad_arguments", "`sql` is required"),
        ({"answer": "", "sql": GOOD_SQL}, "bad_arguments", "non-empty"),
        ({"sql": GOOD_SQL}, "bad_arguments", "non-empty"),
        ({"answer": "2", "sql": GOOD_SQL, "assumptions": "none"}, "bad_arguments", "list of strings"),
        ({"answer": "2", "sql": "delete from marts.dim_branch"}, "rejected", "Only SELECT"),
        ({"answer": "2", "sql": "select * from raw.sale"}, "rejected", "not in marts"),
        ({"answer": "2", "sql": "select nope from marts.dim_branch"}, "failed", "does not run"),
    ],
)
def test_an_invalid_answer_is_refused_and_can_be_corrected(toolbox, arguments, kind, text):
    result, _ = run(
        toolbox,
        [says(call("answer", **arguments)), says(call("answer", answer="2", sql=GOOD_SQL))],
    )
    refused = result.turns[0].tool_steps[0]
    assert refused.error == kind
    assert text in json.loads(refused.result)["error"]
    assert result.stop_reason == "answered"
    assert result.tool_calls == 0


def test_cannot_answer_needs_no_sql_but_needs_a_reason(toolbox):
    result, _ = run(
        toolbox,
        [
            says(call("answer", answer="  ", cannot_answer=True)),
            says(call("answer", answer="The warehouse has no competitor prices.", cannot_answer=True)),
        ],
    )
    assert result.turns[0].tool_steps[0].error == "bad_arguments"
    assert result.stop_reason == "cannot_answer"
    assert result.answer.text == "The warehouse has no competitor prices."


def test_arguments_that_are_not_json_are_reported_back(toolbox):
    broken = ToolCall(id="x", name="run_sql", arguments=None, raw_arguments="{sql: select")
    broken_answer = ToolCall(id="y", name="answer", arguments=None, raw_arguments="{")
    result, _ = run(toolbox, [says(broken), says(broken_answer), says(call("answer", answer="2", sql=GOOD_SQL))])
    assert result.turns[0].tool_steps[0].error == "bad_arguments"
    assert result.turns[1].tool_steps[0].error == "bad_arguments"
    assert result.stop_reason == "answered"


def test_unknown_tool_is_reported_back(toolbox):
    result, _ = run(toolbox, [says(call("search_web", q="x")), says(call("answer", answer="2", sql=GOOD_SQL))])
    assert result.turns[0].tool_steps[0].error == "unknown_tool"
    assert result.stop_reason == "answered"


def test_text_without_a_tool_call_gets_one_nudge(toolbox):
    result, client = run(
        toolbox,
        [says(content="There are 2 branches."), says(call("answer", answer="2", sql=GOOD_SQL))],
    )
    assert result.stop_reason == "answered"
    nudge = client.requests[1][0][-1]
    assert nudge.role == "user" and "answer" in nudge.content


def test_text_twice_ends_the_run_as_no_answer(toolbox):
    result, client = run(toolbox, [says(content="There are 2."), says(content="As I said, 2.")])
    assert result.stop_reason == "no_answer"
    assert result.answer.text == "As I said, 2."
    assert result.answer.cannot_answer is True  # nothing verifiable came out of it
    assert len(client.requests) == 2


def test_tool_call_cap_gives_one_warning_then_stops(toolbox):
    looping = [says(call("list_tables")) for _ in range(5)]
    result, client = run(toolbox, looping, max_tool_calls=3)
    assert result.stop_reason == "step_cap"
    assert result.answer.cannot_answer is True
    assert result.tool_calls == 3
    assert len(client.requests) == 5  # 3 allowed, 1 refused with a warning, 1 refused and stopped
    assert result.turns[3].tool_steps[0].error == "step_cap"
    assert "limit reached (3)" in result.turns[3].tool_steps[0].result


def test_the_model_can_still_answer_after_the_cap_warning(toolbox):
    result, _ = run(
        toolbox,
        [
            says(call("run_sql", sql=GOOD_SQL)),
            says(call("list_tables")),
            says(call("answer", answer="2", sql=GOOD_SQL)),
        ],
        max_tool_calls=1,
    )
    assert result.stop_reason == "answered"
    assert result.tool_calls == 1


def test_endless_bad_answers_stop_at_the_turn_limit(toolbox):
    bad = [says(call("answer", answer="2")) for _ in range(20)]
    result, client = run(toolbox, bad, max_tool_calls=2)
    assert result.stop_reason == "step_cap"
    assert len(client.requests) == 6  # max_tool_calls + 4


def test_token_budget_stops_the_run(toolbox):
    result, client = run(
        toolbox,
        [says(call("list_tables"), tokens=(600, 50)), says(call("list_tables"), tokens=(600, 50))],
        token_budget=1_000,
    )
    assert result.stop_reason == "token_budget"
    assert result.answer.cannot_answer is True
    assert len(client.requests) == 2  # 650 < 1000, 1300 >= 1000: no third request
    assert result.usage.total_tokens == 1_300


def test_provider_failure_ends_the_run_cleanly(toolbox):
    result, _ = run(toolbox, [says(call("list_tables")), LLMError("HTTP 503")])
    assert result.stop_reason == "llm_error"
    assert "HTTP 503" in result.answer.text
    assert result.tool_calls == 1


def test_latency_is_measured_with_the_given_clock(toolbox):
    ticks = iter(range(0, 1000, 5))
    result, _ = run(toolbox, [says(call("answer", answer="2", sql=GOOD_SQL))], clock=lambda: next(ticks))
    assert result.seconds > 0
    assert result.turns[0].seconds == 5
