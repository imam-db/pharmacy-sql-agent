"""The schema card builder, and the card committed in schema/marts.json."""

import json
from pathlib import Path

import pytest

from scripts.build_schema_card import build_card

CARD_PATH = Path(__file__).resolve().parent.parent / "schema" / "marts.json"


def _model(name, *, schema="marts", meta=None, columns=None, description=""):
    return {
        "unique_id": f"model.wh.{name}",
        "resource_type": "model",
        "name": name,
        "schema": schema,
        "meta": meta or {},
        "description": description,
        "columns": {c: {"name": c, "description": d} for c, d in (columns or {}).items()},
    }


def _test(kind, attached, **kwargs):
    return {
        "unique_id": f"test.wh.{kind}_{attached}_{kwargs['column_name']}",
        "resource_type": "test",
        "attached_node": f"model.wh.{attached}",
        "test_metadata": {"name": kind, "kwargs": kwargs},
    }


@pytest.fixture
def manifest():
    nodes = [
        _model("dim_branch", meta={"kind": "dimension", "scd": 1}, columns={"branch_key": "Surrogate key."}),
        _model(
            "fct_sales_line",
            meta={"kind": "fact", "fact_type": "transaction", "grain": "One line item"},
            description="Sales.\n  **Grain: one line item**",
            columns={"branch_key": "", "sale_status": "Status."},
        ),
        _model("stg_sale", schema="staging", columns={"sale_id": ""}),
        _test("relationships", "fct_sales_line", column_name="branch_key", to="ref('dim_branch')", field="branch_key"),
        _test("relationships", "fct_sales_line", column_name="sale_id", to="ref('stg_sale')", field="sale_id"),
        _test("accepted_values", "fct_sales_line", column_name="sale_status", values=["completed", "voided"]),
        _test("not_null", "fct_sales_line", column_name="branch_key"),
    ]
    return {"metadata": {"dbt_version": "1.12.8"}, "nodes": {n["unique_id"]: n for n in nodes}}


def test_only_marts_models_sorted_by_name(manifest):
    card = build_card(manifest, commit="abc123")
    assert [t["name"] for t in card["tables"]] == ["dim_branch", "fct_sales_line"]
    assert card["schema"] == "marts"
    assert card["warehouse"]["commit"] == "abc123"


def test_kind_meta_and_description(manifest):
    fact = build_card(manifest)["tables"][1]
    assert fact["kind"] == "fact"
    assert fact["meta"] == {"fact_type": "transaction", "grain": "One line item"}
    assert fact["description"] == "Sales. **Grain: one line item**"


def test_references_come_from_relationships_tests_within_marts(manifest):
    columns = {c["name"]: c for c in build_card(manifest)["tables"][1]["columns"]}
    assert columns["branch_key"]["references"] == {"table": "dim_branch", "column": "branch_key"}
    assert "references" not in columns["sale_status"]


def test_values_come_from_accepted_values_tests(manifest):
    columns = {c["name"]: c for c in build_card(manifest)["tables"][1]["columns"]}
    assert columns["sale_status"]["values"] == ["completed", "voided"]
    assert "values" not in columns["branch_key"]


def test_types_and_column_order_follow_the_database(manifest):
    types = {"fct_sales_line": [("sale_status", "VARCHAR"), ("net_amount", "DECIMAL(18,2)"), ("branch_key", "VARCHAR")]}
    columns = build_card(manifest, column_types=types)["tables"][1]["columns"]
    assert [(c["name"], c["type"]) for c in columns] == types["fct_sales_line"]
    # A column dbt does not document still appears, with an empty description.
    assert columns[1]["description"] == ""


def test_without_a_database_types_are_empty(manifest):
    columns = build_card(manifest)["tables"][0]["columns"]
    assert columns == [{"name": "branch_key", "type": None, "description": "Surrogate key."}]


# --- the committed card -----------------------------------------------------------------


@pytest.fixture(scope="module")
def card():
    return json.loads(CARD_PATH.read_text(encoding="utf-8"))


def test_committed_card_names_the_warehouse_commit(card):
    assert card["version"] == 1
    assert len(card["warehouse"]["commit"]) == 40


def test_committed_card_tables(card):
    names = [t["name"] for t in card["tables"]]
    assert len(names) == 12
    assert names == sorted(names)
    for table in card["tables"]:
        assert table["kind"] in {"dimension", "fact"}, table["name"]
        assert table["description"], table["name"]
        assert table["columns"], table["name"]
        assert all(column["type"] for column in table["columns"]), table["name"]
        if table["kind"] == "fact":
            assert table["meta"].get("grain"), table["name"]


def test_committed_card_references_resolve(card):
    columns = {t["name"]: {c["name"] for c in t["columns"]} for t in card["tables"]}
    references = [
        (t["name"], c["name"], c["references"]) for t in card["tables"] for c in t["columns"] if "references" in c
    ]
    assert references
    for table, column, target in references:
        assert target["column"] in columns[target["table"]], f"{table}.{column}"
    # Every fact joins to at least one dimension.
    facts = {t["name"] for t in card["tables"] if t["kind"] == "fact"}
    assert facts == {table for table, _, _ in references}


def test_strip_documentation_keeps_only_names_and_types():
    from agent.prompts import build_system_prompt
    from agent.schema import load_card, strip_documentation

    full = load_card()
    bare = strip_documentation(full)
    assert [t["name"] for t in bare["tables"]] == [t["name"] for t in full["tables"]]
    for before, after in zip(full["tables"], bare["tables"]):
        assert set(after) == {"name", "kind", "description", "columns"}
        assert [(c["name"], c["type"]) for c in after["columns"]] == [(c["name"], c["type"]) for c in before["columns"]]
        assert all(set(c) == {"name", "type", "description"} and not c["description"] for c in after["columns"])
    assert full["tables"][0].get("meta")  # the original card is not changed

    for detail in ("keys", "full"):
        prompt = build_system_prompt(bare, domain_notes=False, detail=detail)
        for word in ("Grain", "SCD", "snapshot,", "->", "one of:", "at the time of", "not is_voided"):
            assert word not in prompt.split("Schema:")[1], (detail, word)
    assert "is_voided" in build_system_prompt(bare, domain_notes=False, detail="full")
