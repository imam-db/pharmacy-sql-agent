import datetime as dt
import json

import pytest

from agent.__main__ import main, prices_from_env, render_table
from agent.guard import QueryResult
from agent.loop import run_agent
from agent.tools import ToolBox
from agent.trace import trace_lines, write_trace
from agent.usage import Prices
from tests.fakes import FakeClient, call, says

GOOD_SQL = "select branch_code, city_name from marts.dim_branch order by 1"
STARTED = dt.datetime(2026, 12, 21, 3, 4, 5, tzinfo=dt.UTC)


def script():
    return [
        says(call("run_sql", sql="select * from raw.sale"), content="Trying the raw table."),
        says(call("run_sql", sql=GOOD_SQL)),
        says(call("answer", answer="Two branches.", sql=GOOD_SQL, assumptions=["all branches"])),
    ]


@pytest.fixture
def finished_run(warehouse, card):
    return run_agent("Which branches?", client=FakeClient(script()), toolbox=ToolBox(warehouse, card), system_prompt="S")


def test_trace_lines(finished_run):
    lines = trace_lines(finished_run, started_at=STARTED, settings={"domain_notes": True}, prices=Prices(1.0, 2.0))
    assert [line["type"] for line in lines] == ["run", "turn", "turn", "turn", "end"]
    assert lines[0] == {
        "type": "run",
        "trace_version": 1,
        "started_at": "2026-12-21T03:04:05+00:00",
        "question": "Which branches?",
        "model": "fake-model",
        "settings": {"domain_notes": True},
    }
    first = lines[1]
    assert first["content"] == "Trying the raw table."
    assert first["usage"] == {"input_tokens": 100, "output_tokens": 10, "cached_tokens": 0}
    assert first["tool_calls"][0]["name"] == "run_sql"
    assert first["tool_calls"][0]["arguments"] == {"sql": "select * from raw.sale"}
    assert first["tool_calls"][0]["error"] == "rejected"
    assert "not in marts" in first["tool_calls"][0]["result"]
    end = lines[-1]
    assert end["stop_reason"] == "answered"
    assert end["answer"] == {"text": "Two branches.", "sql": GOOD_SQL, "assumptions": ["all branches"], "cannot_answer": False}
    assert end["row_count"] == 2
    assert end["tool_calls"] == 2
    assert end["usage"] == {"input_tokens": 300, "output_tokens": 30, "cached_tokens": 0}
    assert end["cost"] == pytest.approx(0.00036)


def test_trace_without_prices_has_no_cost(finished_run):
    assert trace_lines(finished_run, started_at=STARTED)[-1]["cost"] is None


def test_write_trace(finished_run, tmp_path):
    path = write_trace(finished_run, tmp_path / "runs", started_at=STARTED)
    assert path.name.startswith("20261221T030405Z-") and path.suffix == ".jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 5 and lines[-1]["type"] == "end"
    assert write_trace(finished_run, tmp_path / "runs", started_at=STARTED) != path  # never overwrites


def test_render_table_formats_numbers_and_notes_hidden_rows():
    result = QueryResult(columns=["branch", "net", "open"], rows=[("JKT-01", 1234567, True), ("BDG-01", 99.5, None)], row_count=40, truncated=True)
    assert render_table(result).splitlines() == [
        "branch  net        open",
        "------  ---------  ----",
        "JKT-01  1,234,567  yes ",
        "BDG-01  99.50          ",
        "... 40 rows in total",
    ]


def test_prices_from_env():
    assert prices_from_env({}) is None
    assert prices_from_env({"LLM_PRICE_INPUT": "3"}) is None
    assert prices_from_env({"LLM_PRICE_INPUT": "3", "LLM_PRICE_OUTPUT": "15"}) == Prices(3.0, 15.0)
    assert prices_from_env({"LLM_PRICE_INPUT": "3", "LLM_PRICE_OUTPUT": "15", "LLM_PRICE_CACHED_INPUT": "0.3"}) == Prices(3.0, 15.0, 0.3)


@pytest.fixture
def card_path(card, tmp_path):
    path = tmp_path / "card.json"
    path.write_text(json.dumps(card), encoding="utf-8")
    return path


def cli(argv, warehouse_path, card_path, tmp_path, **kwargs):
    base = ["--db", str(warehouse_path), "--card", str(card_path), "--runs-dir", str(tmp_path / "runs")]
    return main([*argv, *base], env={}, **kwargs)


def test_cli_prints_answer_sql_table_and_usage(warehouse_path, card_path, tmp_path, capsys):
    code = cli(["Which branches?", "--steps"], warehouse_path, card_path, tmp_path, client=FakeClient(script()))
    out = capsys.readouterr().out
    assert code == 0
    assert "[0] Trying the raw table." in out
    assert '[0] run_sql {"sql": "select * from raw.sale"} (rejected)' in out
    assert "Answer: Two branches." in out
    assert "  - all branches" in out
    assert GOOD_SQL in out
    assert "BDG-01       Bandung" in out
    assert "fake-model: 3 turns, 2 tool calls, 300 input + 30 output tokens" in out
    assert len(list((tmp_path / "runs").glob("*.jsonl"))) == 1


def test_cli_json_output_and_no_trace(warehouse_path, card_path, tmp_path, capsys):
    code = cli(["Which branches?", "--json", "--no-trace"], warehouse_path, card_path, tmp_path, client=FakeClient(script()))
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["answer"] == "Two branches."
    assert payload["rows"] == [["BDG-01", "Bandung"], ["JKT-01", "Jakarta"]]
    assert payload["stop_reason"] == "answered" and payload["trace"] is None and payload["cost"] is None
    assert not (tmp_path / "runs").exists()


def test_cli_variant_flags_change_prompt_and_tools(warehouse_path, card_path, tmp_path, capsys):
    client = FakeClient(script())
    cli(["Q", "--no-domain-notes", "--no-describe", "--no-trace"], warehouse_path, card_path, tmp_path, client=client)
    messages, tools = client.requests[0]
    assert [t.name for t in tools] == ["list_tables", "run_sql", "answer"]
    assert "Rules for this warehouse" not in messages[0].content
    assert "- net_amount DECIMAL(18,2)" in messages[0].content  # full schema when describe_table is off


def test_cli_exit_code_when_the_run_did_not_finish(warehouse_path, card_path, tmp_path, capsys):
    client = FakeClient([says(content="2"), says(content="2")])
    assert cli(["Q", "--no-trace"], warehouse_path, card_path, tmp_path, client=client) == 1
    assert "Stopped (no_answer)" in capsys.readouterr().out


def test_cli_without_configuration_explains_what_to_set(warehouse_path, card_path, tmp_path, capsys):
    assert cli(["Q"], warehouse_path, card_path, tmp_path) == 2
    assert "LLM_BASE_URL, LLM_API_KEY, LLM_MODEL" in capsys.readouterr().err


def test_cli_without_a_warehouse_file(tmp_path, card_path, capsys):
    assert main(["Q", "--db", str(tmp_path / "missing.duckdb"), "--card", str(card_path)], env={}) == 2
    assert "warehouse file not found" in capsys.readouterr().err
