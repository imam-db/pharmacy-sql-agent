"""Ask the warehouse a question.

    uv run --env-file .env python -m agent "Which branch sold the most in March 2025?"

Needs LLM_BASE_URL, LLM_API_KEY and LLM_MODEL (see .env.example) and the warehouse file
(PHARMACY_DUCKDB_PATH, default ../pharmacy-warehouse/data/pharmacy.duckdb).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

from agent.guard import QueryResult, Warehouse
from agent.llm import LLMClient, LLMError, OpenAICompatClient
from agent.loop import MAX_TOOL_CALLS, TOKEN_BUDGET, RunResult, run_agent
from agent.prompts import build_system_prompt
from agent.schema import CARD_PATH, load_card
from agent.tools import ToolBox, to_json_value
from agent.trace import write_trace
from agent.usage import Prices

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT.parent / "pharmacy-warehouse" / "data" / "pharmacy.duckdb"
SHOWN_ROWS = 20


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m agent", description="Ask the pharmacy warehouse a question.")
    parser.add_argument("question")
    parser.add_argument("--db", type=Path, help="warehouse DuckDB file (default: PHARMACY_DUCKDB_PATH or the sibling repo)")
    parser.add_argument("--card", type=Path, default=CARD_PATH, help="schema card (default: schema/marts.json)")
    parser.add_argument("--steps", action="store_true", help="print every tool call and its result")
    parser.add_argument("--json", action="store_true", help="print the result as one JSON object")
    parser.add_argument("--no-domain-notes", action="store_true", help="variant A: schema card only")
    parser.add_argument("--no-describe", action="store_true", help="variant D: no describe_table tool, full schema in the prompt")
    parser.add_argument("--max-tool-calls", type=int, default=MAX_TOOL_CALLS)
    parser.add_argument("--token-budget", type=int, default=TOKEN_BUDGET)
    parser.add_argument("--runs-dir", type=Path, default=ROOT / "runs", help="where the trace is written")
    parser.add_argument("--no-trace", action="store_true")
    return parser.parse_args(argv)


def prices_from_env(env: dict[str, str], prefix: str = "LLM_PRICE") -> Prices | None:
    """Prices per million tokens: <prefix>_INPUT, <prefix>_OUTPUT, optional <prefix>_CACHED_INPUT."""
    if not env.get(f"{prefix}_INPUT") or not env.get(f"{prefix}_OUTPUT"):
        return None
    cached = env.get(f"{prefix}_CACHED_INPUT")
    return Prices(float(env[f"{prefix}_INPUT"]), float(env[f"{prefix}_OUTPUT"]), float(cached) if cached else None)


def main(argv: list[str] | None = None, *, client: LLMClient | None = None, env: dict[str, str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a code page that cannot print "≤"
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv)
    env = dict(os.environ) if env is None else env

    db_path = args.db or Path(env.get("PHARMACY_DUCKDB_PATH") or DEFAULT_DB)
    if not db_path.is_file():
        print(f"error: warehouse file not found: {db_path}\nBuild it in pharmacy-warehouse, or pass --db.", file=sys.stderr)
        return 2
    if client is None:
        try:
            client = OpenAICompatClient.from_env(env)
        except LLMError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    card = load_card(args.card)
    settings = {
        "domain_notes": not args.no_domain_notes,
        "describe_table": not args.no_describe,
        "max_tool_calls": args.max_tool_calls,
        "token_budget": args.token_budget,
        "warehouse_commit": card["warehouse"]["commit"],
    }
    started_at = dt.datetime.now(dt.UTC)
    with Warehouse(db_path) as warehouse:
        toolbox = ToolBox(warehouse, card, describe=not args.no_describe)
        system_prompt = build_system_prompt(
            card,
            domain_notes=not args.no_domain_notes,
            detail="full" if args.no_describe else "keys",
            max_rows=warehouse.max_rows,
        )
        run = run_agent(
            args.question,
            client=client,
            toolbox=toolbox,
            system_prompt=system_prompt,
            max_tool_calls=args.max_tool_calls,
            token_budget=args.token_budget,
        )

    prices = prices_from_env(env)
    trace_path = None if args.no_trace else write_trace(run, args.runs_dir, started_at=started_at, settings=settings, prices=prices)

    if args.json:
        print(json.dumps(as_json(run, prices, trace_path), ensure_ascii=False, indent=2))
    else:
        print(render(run, prices, trace_path, show_steps=args.steps))
    return 0 if run.stop_reason in {"answered", "cannot_answer"} else 1


def render(run: RunResult, prices: Prices | None, trace_path: Path | None, *, show_steps: bool) -> str:
    out: list[str] = []
    if show_steps:
        for turn in run.turns:
            if turn.content:
                out.append(f"[{turn.index}] {turn.content}")
            for step in turn.tool_steps:
                arguments = json.dumps(step.arguments, ensure_ascii=False) if step.arguments is not None else "<invalid JSON>"
                flag = f" ({step.error})" if step.error else ""
                out.append(f"[{turn.index}] {step.name} {arguments}{flag}")
                out.append("    " + _shorten(step.result, 600))
        out.append("")

    answer = run.answer
    heading = {"answered": "Answer", "cannot_answer": "Cannot answer"}.get(run.stop_reason, f"Stopped ({run.stop_reason})")
    out.append(f"{heading}: {answer.text if answer else ''}")
    if answer and answer.assumptions:
        out.append("\nAssumptions:")
        out.extend(f"  - {item}" for item in answer.assumptions)
    if answer and answer.sql:
        out.append("\nSQL:\n" + answer.sql)
    if run.result is not None:
        out.append("\n" + render_table(run.result))

    usage = run.usage
    cached = f" ({usage.cached_tokens} cached)" if usage.cached_tokens else ""
    cost = f", cost {prices.cost(usage):.4f}" if prices else ""
    out.append(
        f"\n{run.model}: {len(run.turns)} turns, {run.tool_calls} tool calls, "
        f"{usage.input_tokens} input{cached} + {usage.output_tokens} output tokens{cost}, {run.seconds:.1f} s"
    )
    if trace_path:
        out.append(f"trace: {trace_path}")
    return "\n".join(out)


def render_table(result: QueryResult) -> str:
    rows = [[_cell(value) for value in row] for row in result.rows[:SHOWN_ROWS]]
    widths = [max(len(str(c)), *(len(row[i]) for row in rows)) if rows else len(str(c)) for i, c in enumerate(result.columns)]
    lines = [
        "  ".join(str(c).ljust(w) for c, w in zip(result.columns, widths, strict=True)),
        "  ".join("-" * w for w in widths),
    ]
    lines.extend("  ".join(cell.ljust(w) for cell, w in zip(row, widths, strict=True)) for row in rows)
    if result.row_count > len(rows):
        lines.append(f"... {result.row_count} rows in total")
    return "\n".join(lines)


def _cell(value: object) -> str:
    value = to_json_value(value)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.2f}"
    return str(value)


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"... ({len(text)} chars)"


def as_json(run: RunResult, prices: Prices | None, trace_path: Path | None) -> dict[str, object]:
    answer = run.answer
    return {
        "question": run.question,
        "model": run.model,
        "stop_reason": run.stop_reason,
        "answer": answer.text if answer else None,
        "sql": answer.sql if answer else None,
        "assumptions": list(answer.assumptions) if answer else [],
        "cannot_answer": answer.cannot_answer if answer else True,
        "columns": run.result.columns if run.result else None,
        "rows": [[to_json_value(v) for v in row] for row in run.result.rows] if run.result else None,
        "row_count": run.result.row_count if run.result else None,
        "turns": len(run.turns),
        "tool_calls": run.tool_calls,
        "usage": {"input_tokens": run.usage.input_tokens, "output_tokens": run.usage.output_tokens, "cached_tokens": run.usage.cached_tokens},
        "cost": round(prices.cost(run.usage), 6) if prices else None,
        "seconds": round(run.seconds, 3),
        "trace": str(trace_path) if trace_path else None,
    }


if __name__ == "__main__":
    raise SystemExit(main())
