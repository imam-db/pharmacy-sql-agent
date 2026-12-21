import datetime as dt
import json
from decimal import Decimal

import pytest

from agent.tools import ToolBox, to_json_value


@pytest.fixture
def toolbox(warehouse, card):
    return ToolBox(warehouse, card)


def test_specs_follow_the_variant(warehouse, card):
    assert [s.name for s in ToolBox(warehouse, card).specs()] == ["list_tables", "describe_table", "run_sql", "answer"]
    assert [s.name for s in ToolBox(warehouse, card, describe=False).specs()] == ["list_tables", "run_sql", "answer"]
    for spec in ToolBox(warehouse, card).specs():
        assert spec.parameters["type"] == "object"
        assert spec.description


def test_list_tables(toolbox):
    out = toolbox.call("list_tables", {})
    assert out.error is None
    assert json.loads(out.content)["tables"] == [
        {"table": "marts.dim_branch", "kind": "dimension, SCD1", "summary": "Pharmacies"},
        {"table": "marts.fct_sales_line", "kind": "fact, transaction", "summary": "Grain: One line item."},
    ]


def test_describe_table_lists_columns_references_and_sampled_values(toolbox):
    out = json.loads(toolbox.call("describe_table", {"table": "marts.fct_sales_line"}).content)
    columns = {c["name"]: c for c in out["columns"]}
    assert out["kind"] == "fact, transaction"
    assert columns["branch_key"]["references"] == "dim_branch.branch_key"
    assert columns["net_amount"] == {"name": "net_amount", "type": "DECIMAL(18,2)", "description": "Net value in IDR."}
    # Key columns and columns with many values are not sampled.
    assert "values" not in columns["branch_key"]
    assert "values" not in columns["sale_no"]

    branch = json.loads(toolbox.call("describe_table", {"table": "dim_branch"}).content)
    values = {c["name"]: c.get("values") for c in branch["columns"]}
    assert values == {"branch_key": None, "branch_code": ["BDG-01", "JKT-01"], "city_name": ["Bandung", "Jakarta"]}


def test_describe_table_prefers_values_from_the_card(warehouse, card):
    card = json.loads(json.dumps(card))
    card["tables"][0]["columns"][2]["values"] = ["Jakarta", "Bandung", "Surabaya"]
    out = json.loads(ToolBox(warehouse, card).call("describe_table", {"table": "dim_branch"}).content)
    assert out["columns"][2]["values"] == ["Jakarta", "Bandung", "Surabaya"]


def test_describe_unknown_table_names_the_tables(toolbox):
    out = toolbox.call("describe_table", {"table": "raw.sale"})
    assert out.error == "bad_arguments"
    assert "dim_branch, fct_sales_line" in json.loads(out.content)["error"]


def test_describe_is_not_callable_when_switched_off(warehouse, card):
    out = ToolBox(warehouse, card, describe=False).call("describe_table", {"table": "dim_branch"})
    assert out.error == "unknown_tool"


def test_run_sql_returns_json_safe_rows(toolbox):
    out = toolbox.call(
        "run_sql",
        {"sql": "select branch_key, sum(net_amount) as net, min(sold_on) as first_day, avg(net_amount) as mean "
                "from marts.fct_sales_line group by 1 order by 1"},
    )
    assert out.error is None
    assert json.loads(out.content) == {
        "columns": ["branch_key", "net", "first_day", "mean"],
        "rows": [["b1", 62750000, "2025-01-01", 251000.0], ["b2", 62500000, "2025-01-02", 250000.0]],
        "row_count": 2,
        "truncated": False,
    }


def test_run_sql_reports_truncation(toolbox):
    out = json.loads(toolbox.call("run_sql", {"sql": "select sale_line_id from marts.fct_sales_line"}).content)
    assert len(out["rows"]) == 200
    assert out["row_count"] == 500
    assert out["truncated"] is True
    assert "first 200 of 500" in out["note"]


def test_run_sql_result_is_cut_to_fit(warehouse, card):
    toolbox = ToolBox(warehouse, card, max_chars=1_000)
    out = toolbox.call("run_sql", {"sql": "select * from marts.fct_sales_line order by 1"})
    payload = json.loads(out.content)
    assert len(out.content) <= 1_000
    assert 1 <= len(payload["rows"]) < 200
    assert payload["truncated"] is True
    assert payload["row_count"] == 500


@pytest.mark.parametrize(
    ("sql", "kind", "text"),
    [
        ("drop table marts.dim_branch", "rejected", "Only SELECT"),
        ("select * from raw.sale", "rejected", "not in marts"),
        ("select nope from marts.dim_branch", "failed", "nope"),
        ("select count(*) from range(100000000000) as a, range(1000) as b", "timeout", "stopped"),
    ],
)
def test_run_sql_errors_come_back_as_results(warehouse_path, card, sql, kind, text):
    from agent.guard import Warehouse

    with Warehouse(warehouse_path, timeout=0.3) as warehouse:
        out = ToolBox(warehouse, card).call("run_sql", {"sql": sql})
    assert out.error == kind
    assert text.lower() in json.loads(out.content)["error"].lower()


@pytest.mark.parametrize(
    ("name", "arguments", "kind"),
    [
        ("run_sql", {}, "bad_arguments"),
        ("run_sql", {"sql": 5}, "bad_arguments"),
        ("run_sql", None, "bad_arguments"),
        ("delete_everything", {}, "unknown_tool"),
        ("answer", {"answer": "x"}, "unknown_tool"),  # the loop handles `answer`, not the toolbox
    ],
)
def test_bad_calls_are_results_not_exceptions(toolbox, name, arguments, kind):
    out = toolbox.call(name, arguments)
    assert out.error == kind
    assert json.loads(out.content)["error"]


def test_to_json_value():
    assert to_json_value(Decimal("12.50")) == 12.5
    assert to_json_value(Decimal("7919080365.00")) == 7919080365
    assert to_json_value(dt.date(2025, 3, 1)) == "2025-03-01"
    assert to_json_value(dt.datetime(2025, 3, 1, 8, 30)) == "2025-03-01T08:30:00"
    assert to_json_value([Decimal("1"), None, True]) == [1, None, True]
    assert to_json_value({"a": Decimal("1.5")}) == {"a": 1.5}
    assert to_json_value(b"x") == "b'x'"
