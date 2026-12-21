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
    con.execute("create table marts.fct_sales_line (sale_line_id bigint, branch_key varchar, net_amount decimal(18, 2))")
    con.execute(
        "insert into marts.fct_sales_line "
        "select i, case when i % 2 = 0 then 'b1' else 'b2' end, i * 1000 from range(1, 501) as t(i)"
    )
    con.execute("create table raw.sale (sale_id bigint, secret varchar)")
    con.execute("insert into raw.sale values (1, 'not for the agent')")
    con.close()
    return path


@pytest.fixture
def warehouse(warehouse_path):
    with Warehouse(warehouse_path) as wh:
        yield wh
