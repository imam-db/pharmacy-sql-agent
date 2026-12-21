"""Generate schema/marts.json from the warehouse's dbt manifest (ADR 0001).

The card is everything the agent knows about the schema: tables, grain, columns,
descriptions, which dimension each foreign key points to, and the closed value lists
of categorical columns. Descriptions, join paths and value lists come from dbt, so nothing about the schema is written by hand in this repo.

    uv run python scripts/build_schema_card.py [--warehouse-repo ../pharmacy-warehouse]

Column types come from the DuckDB file when it is there (dbt does not record them).
Run it again after the warehouse changes, and commit the result.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import duckdb

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "marts"
CARD_VERSION = 1
_REF = re.compile(r"ref\(\s*['\"]([^'\"]+)['\"]\s*\)")


def build_card(
    manifest: dict[str, Any],
    *,
    column_types: dict[str, list[tuple[str, str]]] | None = None,
    commit: str | None = None,
) -> dict[str, Any]:
    """Build the card. `column_types` maps table -> [(column, type)] in table order."""
    column_types = column_types or {}
    models = {
        node["name"]: node
        for node in manifest["nodes"].values()
        if node["resource_type"] == "model" and node["schema"] == SCHEMA
    }
    references = _references(manifest, models)
    accepted = _accepted_values(manifest, models)

    tables = []
    for name in sorted(models):
        node = models[name]
        meta = dict(node.get("meta") or node.get("config", {}).get("meta") or {})
        documented = node.get("columns") or {}
        typed = column_types.get(name)
        ordered = typed if typed is not None else [(column, None) for column in documented]
        columns = []
        for column, data_type in ordered:
            entry: dict[str, Any] = {
                "name": column,
                "type": data_type,
                "description": _clean(documented.get(column, {}).get("description")),
            }
            target = references.get((name, column))
            if target:
                entry["references"] = {"table": target[0], "column": target[1]}
            if (name, column) in accepted:
                entry["values"] = accepted[(name, column)]
            columns.append(entry)
        tables.append(
            {
                "name": name,
                "kind": meta.pop("kind", None),
                "meta": meta,
                "description": _clean(node.get("description")),
                "columns": columns,
            }
        )

    return {
        "version": CARD_VERSION,
        "schema": SCHEMA,
        "warehouse": {
            "repo": "imam-db/pharmacy-warehouse",
            "commit": commit,
            "dbt_version": manifest["metadata"].get("dbt_version"),
        },
        "tables": tables,
    }


def _references(manifest: dict[str, Any], models: dict[str, Any]) -> dict[tuple[str, str], tuple[str, str]]:
    """(table, column) -> (referenced table, referenced column), from dbt relationships tests."""
    by_id = {node["unique_id"]: name for name, node in models.items()}
    found = {}
    for node in manifest["nodes"].values():
        test = node.get("test_metadata") or {}
        if node["resource_type"] != "test" or test.get("name") != "relationships":
            continue
        table = by_id.get(node.get("attached_node"))
        kwargs = test.get("kwargs") or {}
        match = _REF.search(str(kwargs.get("to", "")))
        if table and match and match.group(1) in models:
            found[(table, kwargs["column_name"])] = (match.group(1), kwargs["field"])
    return found


def _accepted_values(manifest: dict[str, Any], models: dict[str, Any]) -> dict[tuple[str, str], list[Any]]:
    """(table, column) -> the closed list of values, from dbt accepted_values tests."""
    by_id = {node["unique_id"]: name for name, node in models.items()}
    found = {}
    for node in manifest["nodes"].values():
        test = node.get("test_metadata") or {}
        if node["resource_type"] != "test" or test.get("name") != "accepted_values":
            continue
        table = by_id.get(node.get("attached_node"))
        kwargs = test.get("kwargs") or {}
        if table and isinstance(kwargs.get("values"), list):
            found[(table, kwargs["column_name"])] = kwargs["values"]
    return found


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())


def read_column_types(duckdb_path: Path) -> dict[str, list[tuple[str, str]]]:
    con = duckdb.connect(str(duckdb_path), read_only=True)
    try:
        rows = con.execute(
            "select table_name, column_name, data_type from information_schema.columns "
            "where table_schema = ? order by table_name, ordinal_position",
            [SCHEMA],
        ).fetchall()
    finally:
        con.close()
    types: dict[str, list[tuple[str, str]]] = {}
    for table, column, data_type in rows:
        types.setdefault(table, []).append((column, data_type))
    return types


def git_commit(repo: Path) -> str:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    commit = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--untracked-files=no"):
        print(f"warning: {repo} has uncommitted changes; the card records {commit[:7]} anyway", file=sys.stderr)
    return commit


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--warehouse-repo", type=Path, default=ROOT.parent / "pharmacy-warehouse")
    parser.add_argument("--manifest", type=Path, help="default: <warehouse-repo>/warehouse/target/manifest.json")
    parser.add_argument("--duckdb", type=Path, help="default: <warehouse-repo>/data/pharmacy.duckdb")
    parser.add_argument("--out", type=Path, default=ROOT / "schema" / "marts.json")
    args = parser.parse_args()

    manifest_path = args.manifest or args.warehouse_repo / "warehouse" / "target" / "manifest.json"
    duckdb_path = args.duckdb or args.warehouse_repo / "data" / "pharmacy.duckdb"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if duckdb_path.is_file():
        column_types = read_column_types(duckdb_path)
    else:
        print(f"warning: {duckdb_path} not found; column types are left empty", file=sys.stderr)
        column_types = None

    card = build_card(manifest, column_types=column_types, commit=git_commit(args.warehouse_repo))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    columns = sum(len(table["columns"]) for table in card["tables"])
    print(f"wrote {args.out}: {len(card['tables'])} tables, {columns} columns")


if __name__ == "__main__":
    main()
