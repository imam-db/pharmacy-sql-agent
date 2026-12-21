"""A tiny stand-in for the warehouse file, so tests need neither the real build nor network."""

import duckdb
import pytest

from agent.guard import Warehouse


@pytest.fixture(scope="session")
def warehouse_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("wh") / "pharmacy.duckdb"
    con = duckdb.connect(str(path))
    con.execute("create schema marts")
    con.execute("create schema raw")
    con.execute("create table marts.dim_branch (branch_key varchar, branch_code varchar, city_name varchar)")
    con.execute("insert into marts.dim_branch values ('b1', 'JKT-01', 'Jakarta'), ('b2', 'BDG-01', 'Bandung')")
    con.execute(
        "create table marts.fct_sales_line "
        "(sale_line_id bigint, branch_key varchar, net_amount decimal(18, 2), sold_on date, sale_no varchar)"
    )
    con.execute(
        "insert into marts.fct_sales_line "
        "select i, case when i % 2 = 0 then 'b1' else 'b2' end, i * 1000, date '2025-01-01' + cast(i % 30 as integer), "
        "'S-' || i from range(1, 501) as t(i)"
    )
    con.execute("create table raw.sale (sale_id bigint, secret varchar)")
    con.execute("insert into raw.sale values (1, 'not for the agent')")
    con.close()
    return path


@pytest.fixture
def warehouse(warehouse_path):
    with Warehouse(warehouse_path) as wh:
        yield wh


@pytest.fixture(scope="session")
def card():
    """A schema card for the tiny warehouse above, in the shape of schema/marts.json."""
    return {
        "version": 1,
        "schema": "marts",
        "warehouse": {"repo": "test", "commit": "0" * 40, "dbt_version": "test"},
        "tables": [
            {
                "name": "dim_branch",
                "kind": "dimension",
                "meta": {"scd": 1, "summary": "Pharmacies"},
                "description": "One row per branch.",
                "columns": [
                    {"name": "branch_key", "type": "VARCHAR", "description": "Surrogate key."},
                    {"name": "branch_code", "type": "VARCHAR", "description": ""},
                    {"name": "city_name", "type": "VARCHAR", "description": ""},
                ],
            },
            {
                "name": "fct_sales_line",
                "kind": "fact",
                "meta": {"fact_type": "transaction", "grain": "One line item"},
                "description": "Sales lines.",
                "columns": [
                    {"name": "sale_line_id", "type": "BIGINT", "description": ""},
                    {
                        "name": "branch_key",
                        "type": "VARCHAR",
                        "description": "",
                        "references": {"table": "dim_branch", "column": "branch_key"},
                    },
                    {"name": "net_amount", "type": "DECIMAL(18,2)", "description": "Net value in IDR."},
                    {"name": "sold_on", "type": "DATE", "description": ""},
                    {"name": "sale_no", "type": "VARCHAR", "description": ""},
                ],
            },
        ],
    }
