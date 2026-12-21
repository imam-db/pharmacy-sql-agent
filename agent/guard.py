"""SQL guard: the only way the agent touches the warehouse.

Two independent layers (spec §6):

1. The connection: the DuckDB file is opened read-only, file and network access is
   switched off, and the configuration is locked so a query cannot switch it back on.
2. The statement: exactly one SELECT, reading only from the `marts` schema (or DuckDB's
   information schema), checked on the parsed statement, not on the text.

Results are cut to a row cap and queries are interrupted after a timeout.
Every message raised here is written for the model: it says what to change.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

DEFAULT_SCHEMA = "marts"
ALLOWED_SCHEMAS = frozenset({DEFAULT_SCHEMA, "information_schema"})
# Table functions that only produce rows from their arguments. Everything else
# (read_csv, glob, query_table, duckdb_* ...) can reach files, other schemas or settings.
ALLOWED_TABLE_FUNCTIONS = frozenset({"range", "generate_series", "unnest"})
# Scalar functions that read the environment or run SQL given as a string.
BLOCKED_FUNCTIONS = frozenset({"getenv", "current_setting", "query", "query_table"})

TIME_ZONE = "Asia/Jakarta"

MAX_ROWS = 200
TIMEOUT_SECONDS = 10.0

# Applied to the database instance when the first connection opens. DuckDB keeps one
# instance per file in a process, so these are global: a second connection to the same
# file inherits them, and the lock makes them permanent for as long as the file is open.
_GLOBAL_SETTINGS = (
    "set global enable_external_access = false",
    "set global python_enable_replacements = false",
    # The pharmacy runs on Jakarta time. Without this, casting a timestamp to a date would
    # depend on the time zone of the machine running the agent.
    f"set global TimeZone = '{TIME_ZONE}'",
    "set global lock_configuration = true",
)
# The search path is per connection and the lock does not cover it: a session can still
# change `schema`. That is why `validate` rejects SET and checks unqualified names
# against the marts tables.
_SESSION_SETTINGS = (f"set schema = '{DEFAULT_SCHEMA}'",)
_EXPECTED = {
    "enable_external_access": False,
    "python_enable_replacements": False,
    "lock_configuration": True,
    "TimeZone": TIME_ZONE,
    "schema": DEFAULT_SCHEMA,
}


class GuardError(ValueError):
    """The statement was rejected before it ran."""


class QueryError(RuntimeError):
    """DuckDB could not run the statement (unknown column, type error ...)."""


class QueryTimeout(QueryError):
    """The statement ran longer than the timeout and was interrupted."""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]  # at most the row cap
    row_count: int  # rows the query returns in total
    truncated: bool


def validate(sql: str, *, tables: frozenset[str], catalog: str) -> str:
    """Return the statement ready to run, or raise GuardError.

    `tables` are the table names in the default schema; `catalog` is the name of the
    attached warehouse database.
    """
    if not sql or not sql.strip():
        raise GuardError("Empty query. Send one SELECT statement.")

    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as exc:
        raise GuardError(f"SQL syntax error: {_first_line(exc)}") from exc

    if len(statements) != 1:
        raise GuardError(f"Send exactly one statement; got {len(statements)}.")
    statement = statements[0]
    if statement.type != duckdb.StatementType.SELECT:
        kind = statement.type.name
        raise GuardError(f"Only SELECT is allowed; got {kind}. The warehouse is read-only.")

    clean = statement.query.strip().rstrip(";").strip()
    tree = _parse_tree(clean)

    cte_names = {name.lower() for name in _cte_names(tree)}
    known = {name.lower() for name in tables} | cte_names
    for node in _walk(tree):
        _check_node(node, known=known, catalog=catalog.lower())
    return clean


# One in-memory connection, used only to parse. It holds no data and never runs the query.
_parser: duckdb.DuckDBPyConnection | None = None
_parser_lock = threading.Lock()


def _parse_tree(sql: str) -> dict[str, Any]:
    global _parser
    with _parser_lock:
        if _parser is None:
            _parser = duckdb.connect()
        raw = _parser.execute("select json_serialize_sql(?)", [sql]).fetchone()[0]
    tree = json.loads(raw)
    if tree.get("error"):
        raise GuardError(
            "Only plain SELECT queries are allowed (no PIVOT statement, no SHOW or DESCRIBE). "
            "Use the describe_table tool for column details."
        )
    return tree


def _walk(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _cte_names(tree: dict[str, Any]) -> list[str]:
    names = []
    for node in _walk(tree):
        cte_map = node.get("cte_map")
        if isinstance(cte_map, dict):
            names.extend(entry["key"] for entry in cte_map.get("map") or [])
    return names


def _check_node(node: dict[str, Any], *, known: set[str], catalog: str) -> None:
    node_type = node.get("type")

    if node_type == "BASE_TABLE":
        table = node.get("table_name") or ""
        schema = (node.get("schema_name") or "").lower()
        node_catalog = (node.get("catalog_name") or "").lower()
        shown = ".".join(part for part in (node_catalog, schema, table) if part)
        if node_catalog and node_catalog != catalog:
            raise GuardError(f"Table {shown!r} is outside the warehouse. Use tables in marts.")
        if schema and schema not in ALLOWED_SCHEMAS:
            raise GuardError(f"Table {shown!r} is not in marts. Only the marts schema may be queried.")
        if not schema and table.lower() not in known:
            raise GuardError(
                f"Unknown table {shown!r}. Use a marts table (see list_tables) or a CTE defined in the query."
            )

    elif node_type == "SHOW_REF":
        raise GuardError("SHOW, DESCRIBE and SUMMARIZE are not allowed. Use the describe_table tool.")

    elif node_type == "TABLE_FUNCTION":
        name = ((node.get("function") or {}).get("function_name") or "").lower()
        if name not in ALLOWED_TABLE_FUNCTIONS:
            raise GuardError(f"Table function {name or '?'}() is not allowed. Query marts tables directly.")

    if node.get("class") == "FUNCTION":
        name = (node.get("function_name") or "").lower()
        if name in BLOCKED_FUNCTIONS:
            raise GuardError(f"Function {name}() is not allowed.")


def _first_line(exc: Exception) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__


class Warehouse:
    """A locked-down, read-only connection to the warehouse file."""

    def __init__(
        self,
        path: str | Path,
        *,
        max_rows: int = MAX_ROWS,
        timeout: float = TIMEOUT_SECONDS,
    ) -> None:
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"Warehouse file not found: {path}")
        self.max_rows = max_rows
        self.timeout = timeout
        self._con = duckdb.connect(str(path), read_only=True)
        try:
            self._lock_down()
        except Exception:
            self._con.close()
            raise
        self.catalog: str = self._con.execute("select current_database()").fetchone()[0]
        self.tables: frozenset[str] = frozenset(
            row[0]
            for row in self._con.execute(
                "select table_name from information_schema.tables where table_schema = ?",
                [DEFAULT_SCHEMA],
            ).fetchall()
        )

    def _lock_down(self) -> None:
        def setting(name: str) -> Any:
            return self._con.execute("select current_setting(?)", [name]).fetchone()[0]

        if not setting("lock_configuration"):  # already locked: another connection did this
            for statement in _GLOBAL_SETTINGS:
                self._con.execute(statement)
        for statement in _SESSION_SETTINGS:
            self._con.execute(statement)
        # Never trust the lock-down blindly: a connection that is not what we expect is not used.
        wrong = {name: setting(name) for name, value in _EXPECTED.items() if setting(name) != value}
        if wrong:
            raise RuntimeError(f"The warehouse connection is not locked down as expected: {wrong}")

    def __enter__(self) -> Warehouse:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._con.close()

    def validate(self, sql: str) -> str:
        return validate(sql, tables=self.tables, catalog=self.catalog)

    def run(self, sql: str) -> QueryResult:
        """Validate and run one SELECT. Raises GuardError, QueryError or QueryTimeout."""
        clean = self.validate(sql)

        # The timer interrupts the query; the lock keeps a late timer from interrupting
        # a query that has already finished (and so the next one).
        lock = threading.Lock()
        finished = False

        def interrupt() -> None:
            with lock:
                if not finished:
                    self._con.interrupt()

        timer = threading.Timer(self.timeout, interrupt)
        timer.daemon = True
        timer.start()
        try:
            cursor = self._con.execute(clean)
            columns = [column[0] for column in cursor.description]
            rows = cursor.fetchmany(self.max_rows + 1)
            truncated = len(rows) > self.max_rows
            row_count = len(rows)
            if truncated:
                rows = rows[: self.max_rows]
                # Newlines keep a trailing "-- comment" from swallowing the closing bracket.
                row_count = self._con.execute(
                    f"select count(*) from (\n{clean}\n) as guarded_query"
                ).fetchone()[0]
        except duckdb.InterruptException as exc:
            raise QueryTimeout(
                f"Query stopped after {self.timeout:g} s. Aggregate or filter more narrowly."
            ) from exc
        except duckdb.Error as exc:
            raise QueryError(str(exc).strip()[:600]) from exc
        finally:
            with lock:
                finished = True
            timer.cancel()

        return QueryResult(columns=columns, rows=rows, row_count=row_count, truncated=truncated)
