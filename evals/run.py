"""Run the evaluation set against one variant and write a report (spec §7, §8).

    uv run --env-file .env python -m evals.run --variant B              # dev split
    uv run --env-file .env python -m evals.run --variant B --split test # held-out numbers
    uv run python -m evals.run --dry-run                                # check the gold SQL, no model

Costs money: every question is several model calls. `--max-tokens` and `--max-cost` stop the run.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from agent.__main__ import DEFAULT_DB, prices_from_env
from agent.guard import GuardError, QueryError, Warehouse
from agent.llm import LLMClient, LLMError, OpenAICompatClient
from agent.loop import MAX_TOOL_CALLS, TOKEN_BUDGET, RunResult, run_agent
from agent.prompts import build_system_prompt
from agent.schema import CARD_PATH, load_card, strip_documentation
from agent.tools import ToolBox
from agent.trace import write_trace
from agent.usage import Prices, Usage
from evals.questions import CATEGORIES, SETS, Question, load_questions
from evals.score import results_match

ROOT = Path(__file__).resolve().parent.parent
VARIANTS_DIR = Path(__file__).resolve().parent / "variants"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
SCORING_MAX_ROWS = 10_000  # the scorer compares whole results, not the 200 rows the model sees
SQL_ERRORS = {"rejected", "failed", "timeout"}


@dataclass(frozen=True)
class Variant:
    name: str
    description: str = ""
    domain_notes: bool = True
    describe_table: bool = True
    documentation: bool = True  # false: the schema card keeps only table names, column names and types
    glossary: str | None = None  # path to a glossary file, relative to the repo root
    model: str | None = None  # literal model name; otherwise read from `model_env`
    model_env: str = "LLM_MODEL"
    prices: Prices | None = None  # literal prices; otherwise read from `price_env_prefix`
    price_env_prefix: str = "LLM_PRICE"
    max_tool_calls: int = MAX_TOOL_CALLS
    token_budget: int = TOKEN_BUDGET


def load_variant(name_or_path: str) -> Variant:
    path = Path(name_or_path)
    if not path.is_file():
        path = VARIANTS_DIR / f"{name_or_path}.yml"
    if not path.is_file():
        known = ", ".join(sorted(p.stem for p in VARIANTS_DIR.glob("*.yml")))
        raise ValueError(f"No variant {name_or_path!r}. Known: {known}.")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    unknown = set(raw) - set(Variant.__dataclass_fields__)
    if unknown:
        raise ValueError(f"{path.name}: unknown fields {sorted(unknown)}")
    if isinstance(raw.get("prices"), dict):
        raw["prices"] = Prices(**raw["prices"])
    return Variant(**raw)


@dataclass
class Record:
    id: str
    category: str
    split: str
    tags: tuple[str, ...]
    correct: bool
    reason: str  # why it was marked wrong; empty when correct
    stop_reason: str
    turns: int
    tool_calls: int
    sql_errors: int
    usage: Usage
    seconds: float
    cost: float | None
    agent_sql: str | None
    cannot_answer: bool
    trace: str | None = None


def grade(question: Question, run: RunResult, warehouse: Warehouse) -> tuple[bool, str]:
    """Correct or not, and why not. `warehouse` must allow enough rows to compare whole results."""
    answer = run.answer
    if run.stop_reason not in {"answered", "cannot_answer"} or answer is None:
        return False, f"run stopped: {run.stop_reason}"
    if not question.answerable:
        return (True, "") if answer.cannot_answer else (False, "answered a question the warehouse cannot answer")
    if answer.cannot_answer:
        return False, "said it cannot answer"
    try:
        got = warehouse.run(answer.sql or "")
    except (GuardError, QueryError) as exc:
        return False, f"answer SQL failed: {exc}"
    if got.truncated:
        return False, f"answer SQL returns more than {warehouse.max_rows} rows"
    for sql in question.gold_sql:
        gold = warehouse.run(sql)
        if gold.truncated:
            raise ValueError(f"{question.id}: gold SQL returns more than {warehouse.max_rows} rows")
        if results_match(gold.rows, got.rows, mode=question.compare or "set"):
            if question.category == "ambiguous" and not answer.assumptions:
                return False, "right result, but no assumption stated for an ambiguous question"
            return True, ""
    return False, "result differs from the gold result"


@dataclass
class EvalRun:
    records: list[Record] = field(default_factory=list)
    stopped_early: str = ""  # why the run stopped before the last question, if it did
    skipped: int = 0


def run_eval(
    questions: list[Question],
    *,
    client: LLMClient,
    db_path: Path,
    card: dict[str, Any],
    variant: Variant,
    prices: Prices | None = None,
    glossary_text: str | None = None,
    traces_dir: Path | None = None,
    max_total_tokens: int | None = None,
    max_cost: float | None = None,
    on_record: Callable[[Record], None] | None = None,
) -> EvalRun:
    result = EvalRun()
    spent = Usage()
    settings = {"variant": variant.name, "domain_notes": variant.domain_notes, "describe_table": variant.describe_table, "documentation": variant.documentation,
                "glossary": bool(glossary_text), "warehouse_commit": card["warehouse"]["commit"]}
    if not variant.documentation:
        card = strip_documentation(card)
    with Warehouse(db_path) as warehouse, Warehouse(db_path, max_rows=SCORING_MAX_ROWS, timeout=60.0) as scoring:
        toolbox = ToolBox(warehouse, card, describe=variant.describe_table)
        system_prompt = build_system_prompt(
            card,
            domain_notes=variant.domain_notes,
            glossary=glossary_text,
            detail="keys" if variant.describe_table else "full",
            max_rows=warehouse.max_rows,
        )
        for index, question in enumerate(questions):
            if max_total_tokens is not None and spent.total_tokens >= max_total_tokens:
                result.stopped_early = f"token cap of {max_total_tokens} reached"
            elif max_cost is not None and prices is not None and prices.cost(spent) >= max_cost:
                result.stopped_early = f"cost cap of {max_cost} reached"
            if result.stopped_early:
                result.skipped = len(questions) - index
                break

            started_at = dt.datetime.now(dt.UTC)
            run = run_agent(
                question.question,
                client=client,
                toolbox=toolbox,
                system_prompt=system_prompt,
                max_tool_calls=variant.max_tool_calls,
                token_budget=variant.token_budget,
            )
            spent = spent + run.usage
            correct, reason = grade(question, run, scoring)
            trace = None
            if traces_dir is not None:
                trace = write_trace(run, traces_dir, started_at=started_at, prices=prices,
                                    settings={**settings, "question_id": question.id}).name
            record = Record(
                id=question.id,
                category=question.category,
                split=question.split,
                tags=question.tags,
                correct=correct,
                reason=reason,
                stop_reason=run.stop_reason,
                turns=len(run.turns),
                tool_calls=run.tool_calls,
                sql_errors=sum(step.error in SQL_ERRORS for turn in run.turns for step in turn.tool_steps),
                usage=run.usage,
                seconds=run.seconds,
                cost=None if prices is None else prices.cost(run.usage),
                agent_sql=run.answer.sql if run.answer else None,
                cannot_answer=bool(run.answer and run.answer.cannot_answer),
                trace=trace,
            )
            result.records.append(record)
            if on_record:
                on_record(record)
    return result


def _accuracy(records: list[Record]) -> dict[str, Any]:
    correct = sum(r.correct for r in records)
    return {"correct": correct, "total": len(records), "accuracy": correct / len(records) if records else None}


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def summarize(records: list[Record]) -> dict[str, Any]:
    n = len(records)
    with_errors = [r for r in records if r.sql_errors]
    usage = sum((r.usage for r in records), Usage())
    costs = [r.cost for r in records if r.cost is not None]
    return {
        "overall": _accuracy(records),
        "by_category": {c: _accuracy([r for r in records if r.category == c]) for c in CATEGORIES if any(r.category == c for r in records)},
        "by_split": {s: _accuracy([r for r in records if r.split == s]) for s in ("dev", "test") if any(r.split == s for r in records)},
        "business_term": _accuracy([r for r in records if "business_term" in r.tags]),
        "stop_reasons": dict(Counter(r.stop_reason for r in records)),
        "mean_tool_calls": sum(r.tool_calls for r in records) / n if n else None,
        "sql_error_share": len(with_errors) / n if n else None,
        "recovered_share": sum(r.correct for r in with_errors) / len(with_errors) if with_errors else None,
        "tokens": asdict(usage),
        "mean_tokens_per_question": usage.total_tokens / n if n else None,
        "cost_total": sum(costs) if costs else None,
        "cost_per_question": sum(costs) / len(costs) if costs else None,
        "latency_p50": _percentile([r.seconds for r in records], 0.50),
        "latency_p95": _percentile([r.seconds for r in records], 0.95),
    }


def _pct(part: dict[str, Any]) -> str:
    if not part["total"]:
        return "–"
    return f"{part['correct']}/{part['total']} ({part['accuracy']:.0%})"


def _num(value: float | None, pattern: str = "{:.2f}") -> str:
    return "–" if value is None else pattern.format(value)


def render_report(meta: dict[str, Any], summary: dict[str, Any], records: list[Record]) -> str:
    lines = [
        f"# Evaluation: variant {meta['variant']}, {meta['split']} split" + (f", {meta['set']} set" if meta.get("set", "main") != "main" else ""),
        "",
        f"- Date: {meta['date']}",
        f"- Model: `{meta['model']}`"
        + (f", temperature {meta['temperature']:g}" if meta.get("temperature") is not None else ", provider's default temperature"),
        f"- Variant: {meta['variant']} — {meta['description']}",
        f"- Warehouse commit: `{meta['warehouse_commit'][:7]}`",
        f"- Questions: {summary['overall']['total']} run" + (f", {meta['skipped']} skipped ({meta['stopped_early']})" if meta.get("stopped_early") else ""),
        "",
        "## Result",
        "",
        "| Measure | Value |",
        "| --- | --- |",
        f"| Accuracy | {_pct(summary['overall'])} |",
        *(f"| Accuracy, {split} split | {_pct(part)} |" for split, part in summary["by_split"].items()),
        f"| Accuracy, business-term questions | {_pct(summary['business_term'])} |",
        f"| Mean tool calls per question | {_num(summary['mean_tool_calls'])} |",
        f"| Questions with at least one SQL error | {_num(summary['sql_error_share'], '{:.0%}')} |",
        f"| ... of which still answered correctly | {_num(summary['recovered_share'], '{:.0%}')} |",
        f"| Tokens (input / cached / output) | {summary['tokens']['input_tokens']:,} / {summary['tokens']['cached_tokens']:,} / {summary['tokens']['output_tokens']:,} |",
        f"| Cost per question | {_num(summary['cost_per_question'], '{:.4f}')} |",
        f"| Cost of the run | {_num(summary['cost_total'], '{:.4f}')} |",
        f"| Latency p50 / p95 | {_num(summary['latency_p50'], '{:.1f}')} s / {_num(summary['latency_p95'], '{:.1f}')} s |",
        "",
        "## By category",
        "",
        "| Category | Accuracy |",
        "| --- | --- |",
        *(f"| {category} | {_pct(part)} |" for category, part in summary["by_category"].items()),
        "",
        "## Stop reasons",
        "",
        "| Stop reason | Questions |",
        "| --- | --- |",
        *(f"| {reason} | {count} |" for reason, count in sorted(summary["stop_reasons"].items())),
        "",
        "## Per question",
        "",
        "| Question | Category | Split | Correct | Tool calls | SQL errors | Tokens | Seconds | Why wrong |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        *(
            f"| {r.id} | {r.category} | {r.split} | {'yes' if r.correct else 'no'} | {r.tool_calls} | {r.sql_errors} | "
            f"{r.usage.total_tokens:,} | {r.seconds:.1f} | {r.reason.replace('|', '/')[:120]} |"
            for r in records
        ),
        "",
    ]
    return "\n".join(lines)


def check_gold(questions: list[Question], db_path: Path) -> int:
    """--dry-run: every gold query must pass the guard, run and return rows. No model call."""
    failures = 0
    with Warehouse(db_path, max_rows=SCORING_MAX_ROWS, timeout=60.0) as warehouse:
        for question in questions:
            for sql in question.gold_sql:
                try:
                    result = warehouse.run(sql)
                    problem = "returns no rows" if result.row_count == 0 else "too many rows" if result.truncated else ""
                except (GuardError, QueryError) as exc:
                    problem = str(exc)
                if problem:
                    failures += 1
                    print(f"FAIL {question.id}: {problem}")
    print(f"{len(questions)} questions checked, {failures} gold queries failed")
    return 1 if failures else 0


def select_questions(questions: list[Question], split: str, ids: list[str] | None, limit: int | None) -> list[Question]:
    if ids:
        unknown = set(ids) - {q.id for q in questions}
        if unknown:
            raise ValueError(f"unknown question ids: {', '.join(sorted(unknown))}")
        questions = [q for q in questions if q.id in ids]
    elif split != "all":
        questions = [q for q in questions if q.split == split]
    return questions[:limit] if limit else questions


def main(argv: list[str] | None = None, *, client: LLMClient | None = None, env: dict[str, str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="python -m evals.run", description="Run the evaluation set against one variant.")
    parser.add_argument("--variant", default="B", help="name in evals/variants/ or a path (default: B)")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev", help="default: dev. Run test only for reported numbers")
    parser.add_argument("--ids", nargs="+", help="run only these question ids")
    parser.add_argument("--limit", type=int, help="run only the first N selected questions")
    parser.add_argument("--max-tokens", type=int, default=3_000_000, help="stop the run after this many tokens in total")
    parser.add_argument("--max-cost", type=float, help="stop the run after this cost (needs prices)")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--card", type=Path, default=CARD_PATH)
    parser.add_argument("--set", choices=sorted(SETS), default="main", dest="question_set", help="question set (default: main)")
    parser.add_argument("--questions", type=Path, help="a questions file, instead of --set")
    parser.add_argument("--out-dir", type=Path, default=RESULTS_DIR)
    parser.add_argument("--runs-dir", type=Path, default=ROOT / "runs")
    parser.add_argument("--dry-run", action="store_true", help="check the gold SQL against the warehouse; no model call")
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env

    db_path = args.db or Path(env.get("PHARMACY_DUCKDB_PATH") or DEFAULT_DB)
    if not db_path.is_file():
        print(f"error: warehouse file not found: {db_path}", file=sys.stderr)
        return 2
    try:
        # questions.yml is "main", questions_hard.yml is "hard"; the name goes into the report file name.
        set_name = (args.questions.stem.removeprefix("questions").lstrip("_-") or "main") if args.questions else args.question_set
        questions = select_questions(load_questions(args.questions or SETS[args.question_set]), args.split, args.ids, args.limit)
        if args.dry_run:
            return check_gold(questions, db_path)
        variant = load_variant(args.variant)
        model = variant.model or env.get(variant.model_env)
        if client is None:
            if not model:
                raise LLMError(f"Variant {variant.name} reads its model from {variant.model_env}, which is not set.")
            client = OpenAICompatClient.from_env({**env, "LLM_MODEL": model})
    except (ValueError, LLMError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    prices = variant.prices or prices_from_env(env, variant.price_env_prefix)
    glossary_text = (ROOT / variant.glossary).read_text(encoding="utf-8") if variant.glossary else None
    card = load_card(args.card)
    now = dt.datetime.now(dt.UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    print(f"variant {variant.name}, model {client.model}, {len(questions)} questions ({args.split})")

    def progress(record: Record) -> None:
        mark = "ok  " if record.correct else "FAIL"
        print(f"  {mark} {record.id:<18} {record.tool_calls} calls, {record.usage.total_tokens:>7,} tokens, {record.seconds:5.1f} s  {record.reason}")

    outcome = run_eval(
        questions,
        client=client,
        db_path=db_path,
        card=card,
        variant=variant,
        prices=prices,
        glossary_text=glossary_text,
        traces_dir=args.runs_dir / f"eval-{stamp}-{variant.name}",
        max_total_tokens=args.max_tokens,
        max_cost=args.max_cost,
        on_record=progress,
    )
    summary = summarize(outcome.records)
    meta = {
        "variant": variant.name,
        "description": variant.description,
        "set": set_name,
        "split": args.split if not args.ids else "selected",
        "date": now.date().isoformat(),
        "model": client.model,
        "temperature": getattr(client, "extra_body", {}).get("temperature"),
        "warehouse_commit": card["warehouse"]["commit"],
        "stopped_early": outcome.stopped_early,
        "skipped": outcome.skipped,
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    base = args.out_dir / f"{stamp}-{variant.name}-{'' if set_name == 'main' else set_name + '-'}{meta['split']}"
    base.with_suffix(".md").write_text(render_report(meta, summary, outcome.records), encoding="utf-8", newline="\n")
    payload = {"meta": meta, "summary": summary, "records": [asdict(r) for r in outcome.records]}
    base.with_suffix(".json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

    print(f"accuracy {_pct(summary['overall'])}; report: {base.with_suffix('.md')}")
    if outcome.stopped_early:
        print(f"stopped early: {outcome.stopped_early}; {outcome.skipped} questions not run", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
