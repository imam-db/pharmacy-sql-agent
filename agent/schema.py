"""The schema card: what the agent knows about the warehouse before it asks.

`schema/marts.json` is generated from dbt (scripts/build_schema_card.py). This module
loads it and renders it as text for the system prompt and for the describe_table tool.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_REPO_CARD = Path(__file__).resolve().parent.parent / "schema" / "marts.json"
_PACKAGED_CARD = Path(__file__).resolve().parent / "_card" / "marts.json"  # where the wheel puts it (pyproject.toml)
# In a checkout the card is at schema/marts.json; installed as a package it travels inside `agent`.
CARD_PATH = _REPO_CARD if _REPO_CARD.exists() or not _PACKAGED_CARD.exists() else _PACKAGED_CARD


def load_card(path: str | Path = CARD_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def strip_documentation(card: dict[str, Any]) -> dict[str, Any]:
    """The card as an undocumented warehouse would give it: table names, column names, types.

    Drops everything that comes from the dbt project: table kind and grain, descriptions,
    foreign-key targets and accepted values. Used by evaluation variants F and G.
    """
    tables = [
        {
            "name": table["name"],
            "kind": "table",
            "description": "",
            "columns": [{"name": c["name"], "type": c["type"], "description": ""} for c in table["columns"]],
        }
        for table in card["tables"]
    ]
    return {**card, "tables": tables}


def find_table(card: dict[str, Any], name: str) -> dict[str, Any] | None:
    wanted = name.strip().lower().removeprefix(f"{card['schema']}.")
    return next((table for table in card["tables"] if table["name"] == wanted), None)


def table_kind(table: dict[str, Any]) -> str:
    """'fact, periodic_snapshot', 'dimension, SCD2', 'dimension'."""
    meta = table.get("meta") or {}
    parts = [table.get("kind") or "table"]
    if meta.get("fact_type"):
        parts.append(meta["fact_type"])
    if meta.get("scd"):
        parts.append(f"SCD{meta['scd']}")
    return ", ".join(parts)


def table_summary(table: dict[str, Any]) -> str:
    meta = table.get("meta") or {}
    if meta.get("grain"):
        return f"Grain: {meta['grain']}."
    return meta.get("summary") or table.get("description") or ""


def is_key_column(column: dict[str, Any]) -> bool:
    return "references" in column or column["name"].endswith("_key")


def render_column(column: dict[str, Any]) -> str:
    line = f"{column['name']} {column['type'] or ''}".rstrip()
    notes = []
    if "references" in column:
        target = column["references"]
        notes.append(f"-> {target['table']}.{target['column']}")
    if column.get("values"):
        notes.append("one of: " + ", ".join(str(value) for value in column["values"]))
    if column.get("description"):
        notes.append(column["description"])
    return line + (" — " + "; ".join(notes) if notes else "")


def render_card(card: dict[str, Any], *, detail: str = "keys") -> str:
    """The card as text. `detail` is "keys" (key columns only) or "full" (every column)."""
    if detail not in {"keys", "full"}:
        raise ValueError(f"detail must be 'keys' or 'full', not {detail!r}")
    blocks = []
    for table in card["tables"]:
        lines = [f"{card['schema']}.{table['name']} ({table_kind(table)})"]
        if table_summary(table):
            lines.append(f"  {table_summary(table)}")
        columns = table["columns"] if detail == "full" else [c for c in table["columns"] if is_key_column(c)]
        lines.extend(f"  - {render_column(column)}" for column in columns)
        if detail == "keys":
            others = [c["name"] for c in table["columns"] if not is_key_column(c)]
            if others:
                lines.append("  other columns: " + ", ".join(others))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
