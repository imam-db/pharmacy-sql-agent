"""The committed evaluation set: shape, balance, and gold SQL that the guard accepts."""

from collections import Counter
from pathlib import Path

import pytest

from agent.guard import Warehouse, validate
from agent.prompts import DOMAIN_NOTES, ROLE
from agent.schema import load_card
from evals.questions import CATEGORIES, load_questions

REAL_WAREHOUSE = Path(__file__).resolve().parent.parent.parent / "pharmacy-warehouse" / "data" / "pharmacy.duckdb"
MINIMUM = {"single": 8, "join": 10, "scd2": 8, "snapshot": 6, "accumulating": 6, "time": 5, "unanswerable": 4, "ambiguous": 3}


@pytest.fixture(scope="module")
def questions():
    return load_questions()


def test_size_and_category_minimums(questions):
    assert len(questions) >= 50
    counts = Counter(q.category for q in questions)
    assert set(counts) == set(CATEGORIES)
    for category, minimum in MINIMUM.items():
        assert counts[category] >= minimum, category


def test_split_is_about_60_40_and_every_category_is_in_both(questions):
    dev = [q for q in questions if q.split == "dev"]
    assert 0.55 <= len(dev) / len(questions) <= 0.65
    for category in CATEGORIES:
        splits = {q.split for q in questions if q.category == category}
        assert splits == {"dev", "test"}, category


def test_business_term_questions_are_in_both_splits(questions):
    tagged = [q for q in questions if "business_term" in q.tags]
    assert len(tagged) >= 12
    assert {q.split for q in tagged} == {"dev", "test"}


def test_question_texts_are_unique_and_end_like_sentences(questions):
    texts = [q.question for q in questions]
    assert len(set(texts)) == len(texts)
    assert all(text[-1] in ".?" for text in texts)


def test_gold_sql_passes_the_guard_against_the_schema_card(questions):
    # No database needed: every table a gold query reads must be a marts table in the card.
    card = load_card()
    tables = frozenset(t["name"] for t in card["tables"])
    for question in questions:
        for sql in question.gold_sql:
            validate(sql, tables=tables, catalog="pharmacy")


def test_held_out_questions_are_not_quoted_in_the_prompt(questions):
    prompt = (ROLE + DOMAIN_NOTES).lower()
    for question in questions:
        if question.split == "test":
            assert question.question.lower() not in prompt, question.id


@pytest.mark.skipif(not REAL_WAREHOUSE.is_file(), reason="needs the warehouse built in ../pharmacy-warehouse")
def test_gold_sql_runs_on_the_real_warehouse_and_returns_rows(questions):
    with Warehouse(REAL_WAREHOUSE, max_rows=10_000, timeout=60.0) as warehouse:
        for question in questions:
            for sql in question.gold_sql:
                result = warehouse.run(sql)
                assert result.row_count >= 1, question.id
                assert not result.truncated, question.id
                if question.compare in {"scalar", "first"}:
                    assert (result.row_count, len(result.columns)) == (1, 1), question.id
                    assert result.rows[0][0] is not None, question.id


@pytest.mark.skipif(not REAL_WAREHOUSE.is_file(), reason="needs the warehouse built in ../pharmacy-warehouse")
def test_ambiguous_readings_do_not_all_agree(questions):
    # If every reading gave the same result, the question would not be ambiguous in this data.
    with Warehouse(REAL_WAREHOUSE, max_rows=10_000) as warehouse:
        for question in questions:
            if question.category == "ambiguous":
                results = {tuple(warehouse.run(sql).rows) for sql in question.gold_sql}
                assert len(results) > 1, question.id


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"id": "x", "category": "single", "split": "dev", "question": "Q?"}, "gold_sql is required"),
        ({"id": "x", "category": "single", "split": "dev", "question": "Q?", "gold_sql": "select 1"}, "compare must be"),
        ({"id": "x", "category": "single", "split": "dev", "question": "Q?", "gold_sql": ["select 1", "select 2"], "compare": "set"}, "only ambiguous"),
        ({"id": "x", "category": "ambiguous", "split": "dev", "question": "Q?", "gold_sql": "select 1", "compare": "set"}, "at least two"),
        ({"id": "x", "category": "unanswerable", "split": "dev", "question": "Q?", "gold_sql": "select 1"}, "no gold_sql"),
        ({"id": "x", "category": "nope", "split": "dev", "question": "Q?"}, "unknown category"),
        ({"id": "x", "category": "single", "split": "train", "question": "Q?"}, "split must be"),
        ({"id": "x", "category": "single", "split": "dev"}, "`question` is required"),
        ({"id": "x", "category": "single", "split": "dev", "question": "Q?", "sql": "select 1"}, "unknown fields"),
    ],
)
def test_invalid_entries_are_refused(tmp_path, entry, message):
    import yaml

    path = tmp_path / "q.yml"
    path.write_text(yaml.safe_dump([entry]), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_questions(path)


def test_duplicate_ids_are_refused(tmp_path):
    import yaml

    entry = {"id": "x", "category": "unanswerable", "split": "dev", "question": "Q?"}
    path = tmp_path / "q.yml"
    path.write_text(yaml.safe_dump([entry, entry]), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate question ids: x"):
        load_questions(path)


# --- the hard set (evals/questions_hard.yml) -------------------------------------------------


@pytest.fixture(scope="module")
def hard():
    from evals.questions import SETS

    return load_questions(SETS["hard"])


def test_hard_set_is_split_evenly_and_shares_no_id_or_text_with_the_main_set(hard, questions):
    assert len(hard) >= 25
    dev = [q for q in hard if q.split == "dev"]
    assert 0.45 <= len(dev) / len(hard) <= 0.6
    assert {q.category for q in dev} == {q.category for q in hard if q.split == "test"} | {"ambiguous"}
    assert not {q.id for q in hard} & {q.id for q in questions}
    assert not {q.question.lower() for q in hard} & {q.question.lower() for q in questions}
    assert all(q.question[-1] in ".?" for q in hard)


def test_hard_gold_sql_passes_the_guard_and_held_out_ones_are_not_quoted(hard):
    card = load_card()
    tables = frozenset(t["name"] for t in card["tables"])
    prompt = (ROLE + DOMAIN_NOTES).lower()
    for question in hard:
        for sql in question.gold_sql:
            validate(sql, tables=tables, catalog="pharmacy")
        if question.split == "test":
            assert question.question.lower() not in prompt, question.id


@pytest.mark.skipif(not REAL_WAREHOUSE.is_file(), reason="needs the warehouse built in ../pharmacy-warehouse")
def test_hard_gold_sql_runs_on_the_real_warehouse(hard):
    with Warehouse(REAL_WAREHOUSE, max_rows=10_000, timeout=60.0) as warehouse:
        for question in hard:
            for sql in question.gold_sql:
                result = warehouse.run(sql)
                assert result.row_count >= 1, question.id
                if question.compare in {"scalar", "first"}:
                    assert (result.row_count, len(result.columns)) == (1, 1), question.id
                    assert result.rows[0][0] is not None, question.id
