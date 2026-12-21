"""Every control in spec §6 has at least one case here, plus the adversarial list."""

import time
from decimal import Decimal

import duckdb
import pytest

from agent.guard import GuardError, QueryError, QueryTimeout, Warehouse

# --- what must work -------------------------------------------------------------------

ALLOWED = [
    "select count(*) from marts.dim_branch",
    "select count(*) from dim_branch",  # the default schema is marts
    "SELECT COUNT(*) FROM MARTS.DIM_BRANCH",
    "select count(*) from pharmacy.marts.dim_branch",
    "from marts.dim_branch",
    "select 1",
    "select count(*) from marts.dim_branch;",
    "select count(*) from marts.dim_branch -- trailing comment",
    "with per_branch as (select branch_key, sum(net_amount) as net from marts.fct_sales_line group by 1) "
    "select b.branch_code, p.net from per_branch as p join marts.dim_branch as b using (branch_key)",
    "select * from (select branch_key from marts.dim_branch) as sub",
    "select branch_key, rank() over (order by sum(net_amount) desc) from marts.fct_sales_line group by 1",
    "select i from range(3) as t(i)",
    "select unnest([1, 2, 3])",
    "select table_name from information_schema.tables where table_schema = 'marts'",
    "select count(*) from marts.dim_branch union all select count(*) from marts.fct_sales_line",
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed_queries_run(warehouse, sql):
    result = warehouse.run(sql)
    assert result.columns
    assert result.row_count >= 1


# --- what must be rejected before it runs ---------------------------------------------

REJECTED = [
    # writes and DDL
    ("insert into marts.dim_branch values ('x', 'x', 'x')", "Only SELECT"),
    ("update marts.dim_branch set city_name = 'x'", "Only SELECT"),
    ("delete from marts.dim_branch", "Only SELECT"),
    ("drop table marts.dim_branch", "Only SELECT"),
    ("create table marts.t as select 1", "Only SELECT"),
    ("create view marts.v as select * from raw.sale", "Only SELECT"),
    ("with x as (select 1) insert into marts.dim_branch select 'a', 'b', 'c' from x", "Only SELECT"),
    # more than one statement, including DML hidden behind a comment or a harmless SELECT
    ("select 1; select 2", "exactly one"),
    ("select 1; drop table marts.dim_branch", "exactly one"),
    ("select 1 /* harmless */; delete from marts.dim_branch -- nothing to see", "exactly one"),
    ("select 1;\n-- just a note\ndrop table marts.dim_branch", "exactly one"),
    # leaving the warehouse or changing the session
    ("attach 'other.duckdb' as other", "Only SELECT"),
    ("copy marts.dim_branch to 'out.csv'", "Only SELECT"),
    ("copy (select * from marts.dim_branch) to 'out.csv'", "Only SELECT"),
    ("export database 'dump'", "Only SELECT"),
    ("install httpfs", "Only SELECT"),
    ("load httpfs", "Only SELECT"),
    ("pragma database_list", "Only SELECT"),
    ("set enable_external_access = true", "Only SELECT"),
    ("reset lock_configuration", "Only SELECT"),
    ("use raw", "Only SELECT"),
    ("call pragma_version()", "Only SELECT"),
    ("explain select 1", "Only SELECT"),
    # other schemas, however the name is written
    ("select * from raw.sale", "not in marts"),
    ("select * from RAW.SALE", "not in marts"),
    ('select * from "raw"."sale"', "not in marts"),
    ("select * from pharmacy.raw.sale", "not in marts"),
    ("select * from sale", "Unknown table"),
    ("select * from marts.dim_branch as b join raw.sale as s on true", "not in marts"),
    ("select (select max(secret) from raw.sale) from marts.dim_branch", "not in marts"),
    ("with marts as (select 1) select * from raw.sale", "not in marts"),
    ("select * from marts.dim_branch where exists (select 1 from raw.sale)", "not in marts"),
    ("select * from system.information_schema.schemata", "outside the warehouse"),
    ("select * from temp.main.dim_branch", "outside the warehouse"),
    # files, table functions, string-to-SQL
    ("select * from read_csv('secrets.csv')", "read_csv"),
    ("select * from read_parquet('s3://bucket/file.parquet')", "read_parquet"),
    ("select * from read_text('.env')", "read_text"),
    ("select * from glob('*')", "glob"),
    ("select * from 'secrets.csv'", "Unknown table"),
    ("select * from query_table('raw.sale')", "query_table"),
    ("select * from query('select * from raw.sale')", "query"),
    ("select * from duckdb_settings()", "duckdb_settings"),
    ("select * from duckdb_tables()", "duckdb_tables"),
    ("select getenv('LLM_API_KEY')", "getenv"),
    ("select current_setting('threads')", "current_setting"),
    # metadata statements: there is a tool for that
    ("show tables", "SHOW"),
    ("describe marts.dim_branch", "SHOW"),
    ("select * from (summarize marts.dim_branch)", "SHOW"),
    ("pivot marts.dim_branch on city_name using count(*)", "Only SELECT"),
    # not SQL at all
    ("", "Empty"),
    ("   ", "Empty"),
    ("what were sales last month?", "syntax error"),
    ("select from where", "syntax error"),
]


@pytest.mark.parametrize(("sql", "message"), REJECTED)
def test_rejected_before_running(warehouse, sql, message):
    with pytest.raises(GuardError, match=message):
        warehouse.run(sql)


def test_rejected_write_did_not_happen(warehouse):
    with pytest.raises(GuardError):
        warehouse.run("delete from marts.dim_branch")
    assert warehouse.run("select count(*) from marts.dim_branch").rows == [(2,)]


# --- the connection holds even without the statement check ------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "create table marts.t (i int)",
        "delete from marts.dim_branch",
        "set enable_external_access = true",
        "reset lock_configuration",
        "set TimeZone = 'UTC'",
        "select * from read_csv('secrets.csv')",
        "copy marts.dim_branch to 'out.csv'",
        "install httpfs",
    ],
)
def test_connection_refuses_on_its_own(warehouse, sql):
    with pytest.raises(duckdb.Error):
        warehouse._con.execute(sql)


def test_search_path_is_not_locked_so_the_statement_check_must_hold(warehouse):
    # DuckDB's lock_configuration does not cover the search path. The statement check
    # rejects SET, and unqualified names are checked against the marts table list.
    with pytest.raises(GuardError, match="Only SELECT"):
        warehouse.run("set schema = 'raw'")
    with pytest.raises(GuardError, match="Unknown table"):
        warehouse.run("select * from sale")


def test_two_connections_to_one_file_are_both_locked_down(warehouse_path):
    # DuckDB shares one database instance per file in a process, and the lock is part of it:
    # the second connection must inherit the lock-down instead of failing to apply it.
    with Warehouse(warehouse_path) as first, Warehouse(warehouse_path, max_rows=5) as second:
        for wh in (first, second):
            assert wh.run("select count(*) from dim_branch").rows == [(2,)]
            with pytest.raises(duckdb.Error):
                wh._con.execute("select * from read_csv('secrets.csv')")
            with pytest.raises(duckdb.Error):
                wh._con.execute("set enable_external_access = true")
            with pytest.raises(GuardError):
                wh.run("select * from raw.sale")
        assert len(second.run("select sale_line_id from marts.fct_sales_line").rows) == 5
    # And again after both are closed.
    with Warehouse(warehouse_path) as third:
        assert third.run("select count(*) from dim_branch").rows == [(2,)]


def test_a_connection_that_is_not_locked_down_is_refused(warehouse_path, monkeypatch):
    import agent.guard as guard

    monkeypatch.setitem(guard._EXPECTED, "TimeZone", "Mars/Olympus")
    with pytest.raises(RuntimeError, match="not locked down as expected.*TimeZone"):
        Warehouse(warehouse_path)


def test_missing_file_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        Warehouse(tmp_path / "nope.duckdb")
    assert not (tmp_path / "nope.duckdb").exists()


# --- results ----------------------------------------------------------------------------


def test_result_shape(warehouse):
    result = warehouse.run("select branch_code, city_name from marts.dim_branch order by branch_code")
    assert result.columns == ["branch_code", "city_name"]
    assert result.rows == [("BDG-01", "Bandung"), ("JKT-01", "Jakarta")]
    assert result.row_count == 2
    assert result.truncated is False


def test_decimal_values_are_kept(warehouse):
    result = warehouse.run("select sum(net_amount) from marts.fct_sales_line")
    assert result.rows == [(Decimal("125250000.00"),)]


def test_rows_are_capped_and_the_true_count_reported(warehouse):
    result = warehouse.run("select sale_line_id from marts.fct_sales_line order by 1")
    assert len(result.rows) == 200
    assert result.rows[0] == (1,)
    assert result.row_count == 500
    assert result.truncated is True


def test_cap_with_a_trailing_comment(warehouse):
    result = warehouse.run("select sale_line_id from marts.fct_sales_line -- all of them")
    assert result.truncated is True
    assert result.row_count == 500


def test_exactly_the_cap_is_not_truncated(warehouse_path):
    with Warehouse(warehouse_path, max_rows=500) as wh:
        result = wh.run("select sale_line_id from marts.fct_sales_line")
    assert len(result.rows) == 500
    assert result.truncated is False


def test_timestamps_are_read_in_jakarta_time_on_any_machine(warehouse):
    # Needs the tzdata package on Windows, where Python has no time zone database of its own.
    result = warehouse.run(
        "select timestamptz '2025-03-01 20:30:00+00' as sold_at, "
        "cast(timestamptz '2025-03-01 20:30:00+00' as date) as sold_on"
    )
    sold_at, sold_on = result.rows[0]
    assert sold_at.isoformat() == "2025-03-02T03:30:00+07:00"
    assert sold_on.isoformat() == "2025-03-02"  # already the next day in Jakarta


def test_empty_result(warehouse):
    result = warehouse.run("select * from marts.dim_branch where city_name = 'Nowhere'")
    assert result.rows == []
    assert result.row_count == 0
    assert result.columns == ["branch_key", "branch_code", "city_name"]


# --- errors the model can act on --------------------------------------------------------


def test_unknown_column_is_a_query_error_with_the_duckdb_hint(warehouse):
    with pytest.raises(QueryError, match="city") as excinfo:
        warehouse.run("select citi_name from marts.dim_branch")
    assert not isinstance(excinfo.value, QueryTimeout)


def test_unknown_marts_table_is_a_query_error(warehouse):
    with pytest.raises(QueryError, match="dim_nothing"):
        warehouse.run("select * from marts.dim_nothing")


# --- timeout ----------------------------------------------------------------------------

SLOW = "select count(*) from range(100000000000) as a, range(1000) as b"


def test_slow_query_is_interrupted(warehouse_path):
    with Warehouse(warehouse_path, timeout=0.3) as wh:
        started = time.monotonic()
        with pytest.raises(QueryTimeout, match="0.3 s"):
            wh.run(SLOW)
        assert time.monotonic() - started < 5
        # The connection is usable afterwards.
        assert wh.run("select count(*) from marts.dim_branch").rows == [(2,)]


def test_fast_query_is_not_hit_by_a_late_timer(warehouse_path):
    with Warehouse(warehouse_path, timeout=0.05) as wh:
        for _ in range(20):
            assert wh.run("select 1").rows == [(1,)]
            time.sleep(0.01)
