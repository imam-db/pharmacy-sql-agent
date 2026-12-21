"""Grading, the runner, the summary and the report, with a scripted model on the tiny warehouse."""

import json

import pytest

from agent.guard import Warehouse
from agent.loop import Answer, RunResult
from agent.usage import Prices, Usage
from evals.questions import Question
from evals.run import Record, Variant, grade, load_variant, main, render_report, run_eval, select_questions, summarize
from tests.fakes import FakeClient, call, says

COUNT = "select count(*) from marts.dim_branch"
BY_BRANCH = "select branch_key, sum(net_amount) from marts.fct_sales_line group by 1"

Q_COUNT = Question("single-x", "single", "dev", "How many branches?", (COUNT,), "scalar")
Q_SET = Question("join-x", "join", "test", "Net per branch?", (BY_BRANCH,), "set", ("business_term",))
Q_NONE = Question("unanswerable-x", "unanswerable", "dev", "Competitor prices?")
Q_AMBIG = Question(
    "ambiguous-x", "ambiguous", "dev", "Best branch?",
    ("select branch_key from marts.fct_sales_line group by 1 order by sum(net_amount) desc limit 1",
     "select branch_key from marts.fct_sales_line group by 1 order by count(*) desc, 1 desc limit 1"),
    "first",
)


@pytest.fixture
def scoring(warehouse_path):
    with Warehouse(warehouse_path, max_rows=10_000) as wh:
        yield wh


def finished(sql=None, *, cannot=False, assumptions=(), stop=None):
    return RunResult(
        question="q", model="m",
        stop_reason=stop or ("cannot_answer" if cannot else "answered"),
        answer=Answer("text", sql, tuple(assumptions), cannot),
    )


def test_grade_correct_and_wrong(scoring):
    assert grade(Q_COUNT, finished(COUNT), scoring) == (True, "")
    assert grade(Q_COUNT, finished("select count(*) as n, 'x' as label from marts.dim_branch"), scoring) == (True, "")
    assert grade(Q_COUNT, finished("select count(*) from marts.fct_sales_line"), scoring) == (False, "result differs from the gold result")
    assert grade(Q_SET, finished("select sum(net_amount) as net, branch_key from marts.fct_sales_line group by branch_key order by 1"), scoring)[0]


def test_grade_cannot_answer_cuts_both_ways(scoring):
    assert grade(Q_NONE, finished(cannot=True), scoring) == (True, "")
    assert grade(Q_NONE, finished(COUNT), scoring) == (False, "answered a question the warehouse cannot answer")
    assert grade(Q_COUNT, finished(cannot=True), scoring) == (False, "said it cannot answer")


def test_grade_a_run_that_did_not_finish_is_wrong(scoring):
    for stop in ("step_cap", "token_budget", "no_answer", "llm_error"):
        assert grade(Q_NONE, finished(cannot=True, stop=stop), scoring) == (False, f"run stopped: {stop}")


def test_grade_ambiguous_needs_a_reading_and_an_assumption(scoring):
    by_net, by_lines = Q_AMBIG.gold_sql
    assert grade(Q_AMBIG, finished(by_net, assumptions=["best = highest net sales"]), scoring) == (True, "")
    assert grade(Q_AMBIG, finished(by_lines, assumptions=["best = most lines"]), scoring) == (True, "")
    assert grade(Q_AMBIG, finished(by_net), scoring) == (False, "right result, but no assumption stated for an ambiguous question")
    assert not grade(Q_AMBIG, finished("select 'nowhere'", assumptions=["a guess"]), scoring)[0]


def test_grade_answer_sql_that_no_longer_runs(scoring):
    correct, reason = grade(Q_COUNT, finished("select nope from marts.dim_branch"), scoring)
    assert not correct and reason.startswith("answer SQL failed")
    correct, reason = grade(Q_COUNT, finished("select * from raw.sale"), scoring)
    assert not correct and "not in marts" in reason


def script_for_three_questions():
    return [
        # single-x: one failed query, then right
        says(call("run_sql", sql="select count(*) from marts.dim_branches")),
        says(call("answer", answer="2", sql=COUNT)),
        # join-x: wrong result
        says(call("answer", answer="x", sql="select branch_key, count(*) from marts.fct_sales_line group by 1")),
        # unanswerable-x: right
        says(call("answer", answer="Not in the warehouse.", cannot_answer=True)),
    ]


def test_run_eval_records_and_traces(warehouse_path, card, tmp_path):
    seen = []
    outcome = run_eval(
        [Q_COUNT, Q_SET, Q_NONE],
        client=FakeClient(script_for_three_questions()),
        db_path=warehouse_path,
        card=card,
        variant=Variant("T"),
        prices=Prices(input=1.0, output=2.0),
        traces_dir=tmp_path / "traces",
        on_record=seen.append,
    )
    assert [r.id for r in outcome.records] == ["single-x", "join-x", "unanswerable-x"]
    assert [r.correct for r in outcome.records] == [True, False, True]
    assert seen == outcome.records
    first = outcome.records[0]
    assert (first.sql_errors, first.tool_calls, first.turns, first.stop_reason) == (1, 1, 2, "answered")
    assert first.usage == Usage(200, 20)
    assert first.cost == pytest.approx(0.00024)
    assert outcome.records[2].cannot_answer is True
    traces = sorted((tmp_path / "traces").glob("*.jsonl"))
    assert len(traces) == 3 and {r.trace for r in outcome.records} == {t.name for t in traces}
    header = json.loads(traces[0].read_text(encoding="utf-8").splitlines()[0])
    assert header["settings"]["variant"] == "T" and "question_id" in header["settings"]
    assert not outcome.stopped_early


def test_run_eval_uses_the_variant(warehouse_path, card):
    client = FakeClient([says(call("answer", answer="2", sql=COUNT))])
    run_eval([Q_COUNT], client=client, db_path=warehouse_path, card=card,
             variant=Variant("D", domain_notes=False, describe_table=False), glossary_text="net_sales: x")
    messages, tools = client.requests[0]
    assert [t.name for t in tools] == ["list_tables", "run_sql", "answer"]
    assert "Rules for this warehouse" not in messages[0].content
    assert "Business glossary:\n\nnet_sales: x" in messages[0].content


def test_run_eval_stops_at_the_token_cap(warehouse_path, card):
    outcome = run_eval(
        [Q_COUNT, Q_SET, Q_NONE],
        client=FakeClient(script_for_three_questions()),
        db_path=warehouse_path, card=card, variant=Variant("T"),
        max_total_tokens=200,
    )
    assert [r.id for r in outcome.records] == ["single-x"]  # 220 tokens spent: no second question
    assert outcome.skipped == 2 and "token cap" in outcome.stopped_early


def test_run_eval_stops_at_the_cost_cap(warehouse_path, card):
    outcome = run_eval(
        [Q_COUNT, Q_SET, Q_NONE],
        client=FakeClient(script_for_three_questions()),
        db_path=warehouse_path, card=card, variant=Variant("T"),
        prices=Prices(input=1.0, output=2.0), max_cost=0.0003,
    )
    assert len(outcome.records) == 2 and outcome.skipped == 1 and "cost cap" in outcome.stopped_early


def record(id, category, split, correct, *, tags=(), errors=0, seconds=1.0, calls=2, stop="answered", cost=0.01):
    return Record(id, category, split, tags, correct, "" if correct else "result differs", stop, 3, calls, errors,
                  Usage(1000, 100, 400), seconds, cost, "select 1", False)


def test_summarize():
    records = [
        record("a", "single", "dev", True, tags=("business_term",), seconds=1.0),
        record("b", "single", "dev", False, errors=2, seconds=2.0),
        record("c", "join", "test", True, errors=1, seconds=3.0, calls=4),
        record("d", "join", "test", False, tags=("business_term",), seconds=10.0, stop="step_cap"),
    ]
    summary = summarize(records)
    assert summary["overall"] == {"correct": 2, "total": 4, "accuracy": 0.5}
    assert summary["by_category"] == {
        "single": {"correct": 1, "total": 2, "accuracy": 0.5},
        "join": {"correct": 1, "total": 2, "accuracy": 0.5},
    }
    assert summary["by_split"]["dev"]["correct"] == 1 and summary["by_split"]["test"]["total"] == 2
    assert summary["business_term"] == {"correct": 1, "total": 2, "accuracy": 0.5}
    assert summary["stop_reasons"] == {"answered": 3, "step_cap": 1}
    assert summary["mean_tool_calls"] == 2.5
    assert summary["sql_error_share"] == 0.5
    assert summary["recovered_share"] == 0.5
    assert summary["tokens"] == {"input_tokens": 4000, "output_tokens": 400, "cached_tokens": 1600}
    assert summary["cost_per_question"] == pytest.approx(0.01) and summary["cost_total"] == pytest.approx(0.04)
    assert (summary["latency_p50"], summary["latency_p95"]) == (2.0, 10.0)


def test_summarize_nothing_and_no_prices():
    empty = summarize([])
    assert empty["overall"] == {"correct": 0, "total": 0, "accuracy": None}
    assert empty["latency_p50"] is None and empty["cost_per_question"] is None
    assert summarize([record("a", "single", "dev", True, cost=None)])["cost_total"] is None


def test_render_report():
    records = [record("a", "single", "dev", True), record("b", "join", "dev", False, errors=1)]
    meta = {"variant": "B", "description": "With notes.", "split": "dev", "date": "2026-12-21", "model": "some-model",
            "warehouse_commit": "e323dbe" + "0" * 33, "stopped_early": "token cap of 5 reached", "skipped": 3}
    text = render_report(meta, summarize(records), records)
    assert "# Evaluation: variant B, dev split" in text
    assert "- Questions: 2 run, 3 skipped (token cap of 5 reached)" in text
    assert "| Accuracy | 1/2 (50%) |" in text
    assert "| single | 1/1 (100%) |" in text
    assert "| Accuracy, business-term questions | – |" in text
    assert "| b | join | dev | no | 2 | 1 | 1,100 | 1.0 | result differs |" in text


def test_select_questions():
    all_questions = [Q_COUNT, Q_SET, Q_NONE, Q_AMBIG]
    assert [q.id for q in select_questions(all_questions, "dev", None, None)] == ["single-x", "unanswerable-x", "ambiguous-x"]
    assert [q.id for q in select_questions(all_questions, "test", None, None)] == ["join-x"]
    assert len(select_questions(all_questions, "all", None, 2)) == 2
    assert [q.id for q in select_questions(all_questions, "dev", ["join-x"], None)] == ["join-x"]
    with pytest.raises(ValueError, match="unknown question ids: nope"):
        select_questions(all_questions, "dev", ["nope"], None)


def test_committed_variants_load():
    assert (load_variant("A").domain_notes, load_variant("A").describe_table) == (False, True)
    assert (load_variant("B").domain_notes, load_variant("B").describe_table) == (True, True)
    assert load_variant("C").model_env == "LLM_MODEL_SMALL" and load_variant("C").price_env_prefix == "LLM_SMALL_PRICE"
    assert load_variant("D").describe_table is False
    with pytest.raises(ValueError, match="Known: A, B, C, D"):
        load_variant("Z")


@pytest.fixture
def eval_files(card, tmp_path):
    import yaml

    card_path = tmp_path / "card.json"
    card_path.write_text(json.dumps(card), encoding="utf-8")
    questions_path = tmp_path / "questions.yml"
    questions_path.write_text(
        yaml.safe_dump([
            {"id": "single-x", "category": "single", "split": "dev", "compare": "scalar", "question": "How many branches?", "gold_sql": COUNT},
            {"id": "unanswerable-x", "category": "unanswerable", "split": "dev", "question": "Competitor prices?"},
            {"id": "join-x", "category": "join", "split": "test", "compare": "set", "question": "Net per branch?", "gold_sql": BY_BRANCH},
        ]),
        encoding="utf-8",
    )
    return ["--card", str(card_path), "--questions", str(questions_path), "--out-dir", str(tmp_path / "results"), "--runs-dir", str(tmp_path / "runs")]


def test_cli_writes_a_report_for_the_dev_split(warehouse_path, eval_files, tmp_path, capsys):
    client = FakeClient([
        says(call("answer", answer="2", sql=COUNT)),
        says(call("answer", answer="Not in the warehouse.", cannot_answer=True)),
    ])
    code = main(["--variant", "B", "--db", str(warehouse_path), *eval_files], client=client, env={})
    out = capsys.readouterr().out
    assert code == 0
    assert "variant B, model fake-model, 2 questions (dev)" in out
    assert "accuracy 2/2 (100%)" in out
    reports = sorted((tmp_path / "results").iterdir())
    assert [p.suffix for p in reports] == [".json", ".md"] and reports[0].stem.endswith("-B-dev")
    payload = json.loads(reports[0].read_text(encoding="utf-8"))
    assert payload["meta"]["model"] == "fake-model" and payload["summary"]["overall"]["correct"] == 2
    assert [r["id"] for r in payload["records"]] == ["single-x", "unanswerable-x"]
    assert len(list((tmp_path / "runs").glob("eval-*-B/*.jsonl"))) == 2


def test_cli_dry_run_checks_gold_sql_without_a_model(warehouse_path, eval_files, capsys):
    assert main(["--dry-run", "--split", "all", "--db", str(warehouse_path), *eval_files], env={}) == 0
    assert "3 questions checked, 0 gold queries failed" in capsys.readouterr().out


def test_cli_without_a_model_configured(warehouse_path, eval_files, capsys):
    assert main(["--variant", "C", "--db", str(warehouse_path), *eval_files], env={}) == 2
    assert "LLM_MODEL_SMALL, which is not set" in capsys.readouterr().err
