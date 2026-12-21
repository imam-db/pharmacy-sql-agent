"""The tools the model can call (spec §4), and the code that runs them.

Every result is a JSON string. Errors are results too: the model reads them and corrects itself.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from agent.guard import GuardError, QueryError, QueryResult, QueryTimeout, Warehouse
from agent.llm import ToolSpec
from agent.schema import find_table, is_key_column, table_kind, table_summary

ANSWER_TOOL = "answer"
SAMPLE_LIMIT = 20  # describe_table lists the values of text columns with at most this many

LIST_TABLES = ToolSpec(
    name="list_tables",
    description="List every table in the marts schema with its kind, grain and a one-line description.",
    parameters={"type": "object", "properties": {}, "additionalProperties": False},
)
DESCRIBE_TABLE = ToolSpec(
    name="describe_table",
    description=(
        "Describe one marts table: every column with its type and description, the dimension a key points to, "
        f"and the distinct values of text columns that have at most {SAMPLE_LIMIT} of them. "
        "Use it before filtering on a value."
    ),
    parameters={
        "type": "object",
        "properties": {"table": {"type": "string", "description": "Table name, for example fct_sales_line."}},
        "required": ["table"],
        "additionalProperties": False,
    },
)
RUN_SQL = ToolSpec(
    name="run_sql",
    description=(
        "Run one read-only SELECT (DuckDB SQL) against the marts schema and get the rows. "
        "Results are cut to a row limit; `row_count` is the true number of rows. Errors come back as a message."
    ),
    parameters={
        "type": "object",
        "properties": {"sql": {"type": "string", "description": "A single SELECT statement."}},
        "required": ["sql"],
        "additionalProperties": False,
    },
)
ANSWER = ToolSpec(
    name=ANSWER_TOOL,
    description=(
        "Give the final answer and stop. Call it alone, after you have seen the result you rely on. "
        "If the warehouse does not hold the data needed, set cannot_answer to true and explain in `answer`."
    ),
    parameters={
        "type": "object",
        "properties": {
            "answer": {"type": "string", "description": "The answer in plain language, with the key numbers."},
            "sql": {
                "type": "string",
                "description": (
                    "The single SELECT whose result is the answer and nothing else: only the rows that were asked "
                    "for. A question about one number gets a query returning one row; do not add context rows "
                    "(filter to the group asked about instead of grouping by it) or a comparison the question did "
                    "not ask for. Do not round or format numbers here; do that in `answer`. Put context in `answer`. "
                    "Leave out when cannot_answer is true."
                ),
            },
            "assumptions": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Choices the question left open, for example 'voided sales excluded'.",
            },
            "cannot_answer": {"type": "boolean", "description": "True when the warehouse lacks the data."},
        },
        "required": ["answer"],
        "additionalProperties": False,
    },
)


@dataclass(frozen=True)
class ToolOutcome:
    content: str  # JSON, sent back to the model
    error: str | None = None  # rejected | failed | timeout | bad_arguments | unknown_tool


class ToolBox:
    def __init__(
        self,
        warehouse: Warehouse,
        card: dict[str, Any],
        *,
        describe: bool = True,
        max_chars: int = 20_000,
    ) -> None:
        self.warehouse = warehouse
        self.card = card
        self.describe = describe  # variant D switches describe_table off
        self.max_chars = max_chars
        self._samples: dict[str, dict[str, list[Any]]] = {}

    def specs(self) -> list[ToolSpec]:
        specs = [LIST_TABLES, RUN_SQL, ANSWER]
        if self.describe:
            specs.insert(1, DESCRIBE_TABLE)
        return specs

    def call(self, name: str, arguments: dict[str, Any] | None) -> ToolOutcome:
        handlers = {"list_tables": self._list_tables, "run_sql": self._run_sql}
        if self.describe:
            handlers["describe_table"] = self._describe_table
        if name not in handlers:
            return error_outcome("unknown_tool", f"Unknown tool {name!r}. Available: {', '.join(sorted(handlers))}, answer.")
        if arguments is None:
            return error_outcome("bad_arguments", "The arguments were not a JSON object. Send them again as valid JSON.")
        return handlers[name](arguments)

    def _list_tables(self, arguments: dict[str, Any]) -> ToolOutcome:
        tables = [
            {
                "table": f"{self.card['schema']}.{table['name']}",
                "kind": table_kind(table),
                "summary": table_summary(table),
            }
            for table in self.card["tables"]
        ]
        return ToolOutcome(_dump({"tables": tables}))

    def _describe_table(self, arguments: dict[str, Any]) -> ToolOutcome:
        name = arguments.get("table")
        table = find_table(self.card, name) if isinstance(name, str) else None
        if table is None:
            known = ", ".join(t["name"] for t in self.card["tables"])
            return error_outcome("bad_arguments", f"No table {name!r} in marts. Tables: {known}.")
        samples = self._sample_values(table)
        columns = []
        for column in table["columns"]:
            entry = {key: column[key] for key in ("name", "type") if column.get(key)}
            if column.get("description"):
                entry["description"] = column["description"]
            if "references" in column:
                entry["references"] = f"{column['references']['table']}.{column['references']['column']}"
            values = column.get("values") or samples.get(column["name"])
            if values:
                entry["values"] = values
            columns.append(entry)
        return ToolOutcome(
            _dump(
                {
                    "table": f"{self.card['schema']}.{table['name']}",
                    "kind": table_kind(table),
                    "summary": table_summary(table),
                    "description": table["description"],
                    "columns": columns,
                }
            )
        )

    def _sample_values(self, table: dict[str, Any]) -> dict[str, list[Any]]:
        """Distinct values of low-cardinality text columns, read once per table."""
        name = table["name"]
        if name in self._samples:
            return self._samples[name]
        candidates = [
            column["name"]
            for column in table["columns"]
            if (column.get("type") or "").upper() == "VARCHAR" and not is_key_column(column) and not column.get("values")
        ]
        samples: dict[str, list[Any]] = {}
        qualified = f'{self.card["schema"]}."{name}"'
        try:
            if candidates:
                counts = self.warehouse.run(
                    "select " + ", ".join(f'count(distinct "{c}")' for c in candidates) + f" from {qualified}"
                ).rows[0]
                for column, count in zip(candidates, counts, strict=True):
                    if 0 < count <= SAMPLE_LIMIT:
                        rows = self.warehouse.run(
                            f'select distinct "{column}" from {qualified} where "{column}" is not null order by 1'
                        ).rows
                        samples[column] = [row[0] for row in rows]
        except (GuardError, QueryError):
            samples = {}  # the card and the file disagree; describe without samples
        self._samples[name] = samples
        return samples

    def _run_sql(self, arguments: dict[str, Any]) -> ToolOutcome:
        sql = arguments.get("sql")
        if not isinstance(sql, str):
            return error_outcome("bad_arguments", "run_sql needs a string argument `sql`.")
        try:
            result = self.warehouse.run(sql)
        except GuardError as exc:
            return error_outcome("rejected", str(exc))
        except QueryTimeout as exc:
            return error_outcome("timeout", str(exc))
        except QueryError as exc:
            return error_outcome("failed", str(exc))
        return ToolOutcome(self._render_result(result))

    def _render_result(self, result: QueryResult) -> str:
        rows = [[to_json_value(value) for value in row] for row in result.rows]
        while True:
            payload: dict[str, Any] = {
                "columns": result.columns,
                "rows": rows,
                "row_count": result.row_count,
                "truncated": len(rows) < result.row_count,
            }
            if payload["truncated"]:
                payload["note"] = (
                    f"Showing the first {len(rows)} of {result.row_count} rows. Aggregate or filter in SQL to see less."
                )
            text = _dump(payload)
            if len(text) <= self.max_chars or len(rows) <= 1:
                return text
            rows = rows[: len(rows) // 2]  # wide rows: halve until the result fits


def to_json_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [to_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): to_json_value(item) for key, item in value.items()}
    return str(value)


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def error_outcome(kind: str, message: str) -> ToolOutcome:
    return ToolOutcome(_dump({"error": message}), error=kind)
