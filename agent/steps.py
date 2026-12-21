"""One tool call, shaped for people: what the results page and the live demo show.

The model sees the whole tool result. A reader sees the SQL, the first rows and the row count,
or the error. The export and the demo service both use this, so a recorded step and a live
step have the same shape.
"""

from __future__ import annotations

import json
from typing import Any

MAX_ROWS_SHOWN = 5
MAX_NOTE = 400


def shorten(text: str | None, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def step_summary(name: str, arguments: Any, result: str | None, error: str | None) -> dict[str, Any]:
    arguments = arguments if isinstance(arguments, dict) else {}
    step: dict[str, Any] = {"tool": name}
    if name == "run_sql":
        step["sql"] = arguments.get("sql", "")
    elif name == "describe_table":
        step["table"] = arguments.get("table", "")
    try:
        parsed = json.loads(result) if result else {}
    except json.JSONDecodeError:
        parsed = {}
    if error:
        message = parsed.get("error") if isinstance(parsed, dict) and parsed.get("error") else error
        step["error"] = shorten(message, MAX_NOTE)
    elif name == "run_sql" and isinstance(parsed, dict) and "columns" in parsed:
        step["columns"] = parsed["columns"]
        step["rows"] = parsed["rows"][:MAX_ROWS_SHOWN]
        step["row_count"] = parsed.get("row_count", len(parsed["rows"]))
    elif name == "list_tables":
        tables = parsed.get("tables", parsed) if isinstance(parsed, dict) else parsed
        step["summary"] = f"{len(tables)} tables"
    elif name == "describe_table" and isinstance(parsed, dict):
        step["summary"] = f"{len(parsed.get('columns', []))} columns"
        if parsed.get("description"):
            step["description"] = shorten(parsed["description"], MAX_NOTE)
    return step
