"""export/agent.json: the contract with the results page (spec §10)."""

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from evals.questions import SETS, load_questions

ROOT = Path(__file__).resolve().parent.parent
EXPORT = ROOT / "export"

spec = importlib.util.spec_from_file_location("export_site", ROOT / "scripts" / "export_site.py")
export_site = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export_site)


@pytest.fixture(scope="module")
def committed():
    return json.loads((EXPORT / "agent.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def questions():
    return {q.id: q for path in SETS.values() for q in load_questions(path)}


def test_the_committed_export_is_what_the_script_builds(committed):
    assert export_site.build() == committed, "run `uv run python scripts/export_site.py` and commit the result"


def test_top_level_contract(committed):
    assert committed["schema_version"] == export_site.SCHEMA_VERSION == "1.0"
    assert set(committed) == {
        "schema_version", "evaluated_on", "models", "temperature", "warehouse_commit", "max_tool_calls",
        "question_sets", "variants", "results", "corrections", "recorded_runs", "guard_examples", "limits",
    }
    assert [v["name"] for v in committed["variants"]] == list(export_site.VARIANT_ORDER)
    assert committed["limits"]


def test_result_cells_add_up(committed):
    names = {v["name"] for v in committed["variants"]}
    seen = set()
    for cell in committed["results"]:
        key = (cell["set"], cell["split"], cell["variant"])
        assert key not in seen
        seen.add(key)
        assert cell["variant"] in names and cell["set"] in SETS and cell["split"] in {"dev", "test"}
        assert cell["runs"] == len(cell["correct_per_run"]) == len(cell["correct_per_run_as_scored"]) == len(cell["reports"])
        assert cell["answers"] == cell["questions"] * cell["runs"]
        assert cell["correct"] == sum(cell["correct_per_run"]) <= cell["answers"]
        assert cell["accuracy"] == round(cell["correct"] / cell["answers"], 4)
        assert sum(c["total"] for c in cell["by_category"].values()) == cell["answers"]
        assert sum(c.get("correct", 0) for c in cell["by_category"].values()) == cell["correct"]
        assert sum(cell["failures"].values()) == cell["answers"] - cell["correct"]
        # A correction only ever adds answers back.
        assert all(fixed >= scored for fixed, scored in zip(cell["correct_per_run"], cell["correct_per_run_as_scored"]))
        for report in cell["reports"]:
            assert (ROOT / "evals" / "results" / report).is_file()


def test_corrections_point_at_real_reports_and_wrong_records(committed):
    for item in committed["corrections"]:
        report = json.loads((ROOT / "evals" / "results" / item["report"]).read_text(encoding="utf-8"))
        record = next(r for r in report["records"] if r["id"] == item["question_id"])
        assert not record["correct"] and item["reason"]


def test_recorded_runs_use_dev_questions_and_existing_traces(committed, questions):
    entries = yaml.safe_load((EXPORT / "recorded_runs.yml").read_text(encoding="utf-8"))
    assert [e["id"] for e in entries] == [r["id"] for r in committed["recorded_runs"]]
    outcomes = {r["outcome"] for r in committed["recorded_runs"]}
    assert outcomes == {"correct", "wrong", "no_answer"}, "show successes and both kinds of failure"
    for entry, run in zip(entries, committed["recorded_runs"]):
        question = questions[entry["question_id"]]
        assert question.split == "dev", f"{entry['id']} would publish a held-out question"
        assert run["question"] == question.question
        assert (EXPORT / "traces" / f"{entry['id']}.jsonl").is_file()
        assert run["steps"], entry["id"]
        for step in run["steps"]:
            assert step["tool"] in {"run_sql", "describe_table", "list_tables"}
            assert len(step.get("rows", [])) <= export_site.MAX_ROWS_SHOWN
        if run["outcome"] == "no_answer":
            assert not run["answer"]["sql"]


def test_no_held_out_question_text_is_in_the_export(committed, questions):
    text = json.dumps(committed, ensure_ascii=False).lower()
    for question in questions.values():
        if question.split == "test":
            assert question.question.lower() not in text, question.id


def test_a_held_out_question_cannot_be_recorded(questions):
    held_out = next(q for q in questions.values() if q.split == "test")
    entry = {"id": "voided-sales", "title": "x", "why": "x", "variant": "B", "outcome": "correct", "question_id": held_out.id}
    with pytest.raises(ValueError, match="held out"):
        export_site.recorded_run(entry, questions)


def test_guard_examples_are_refused_with_a_message(committed):
    assert len(committed["guard_examples"]) == len(export_site.GUARD_EXAMPLES)
    assert all(example["message"] for example in committed["guard_examples"])


def test_no_secret_or_local_path_in_the_export():
    for path in [EXPORT / "agent.json", *sorted((EXPORT / "traces").glob("*.jsonl"))]:
        text = path.read_text(encoding="utf-8").lower()
        for needle in ("api_key", "authorization", "bearer ", "llm_base_url", "imamx", "\\users\\"):
            assert needle not in text, (path.name, needle)
