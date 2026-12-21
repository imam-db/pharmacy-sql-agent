"""Build export/agent.json: the data behind the static results page (spec §10).

Reads the committed evaluation reports (evals/results/*.json), the corrections file next to
them, the hand-picked recorded runs (export/recorded_runs.yml with export/traces/*.jsonl) and
the guard. Makes no model call and opens no database, so the export can be rebuilt anywhere:

    uv run python scripts/export_site.py

The file is generated and committed; do not edit it by hand. Its shape is the contract with
the page, versioned by SCHEMA_VERSION and checked by tests/test_export.py.
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.guard import GuardError, validate  # noqa: E402
from agent.loop import MAX_TOOL_CALLS  # noqa: E402
from agent.schema import load_card  # noqa: E402
from evals.questions import SETS, load_questions  # noqa: E402
from evals.run import load_variant  # noqa: E402

SCHEMA_VERSION = "1.0"  # same key and form as the warehouse case contract; a breaking change makes it 2.0
RESULTS_DIR = ROOT / "evals" / "results"
EXPORT_DIR = ROOT / "export"
OUT_PATH = EXPORT_DIR / "agent.json"
MAX_ROWS_SHOWN = 5
MAX_TEXT = 600

# Statements the guard refuses, shown on the page with the message the model gets back.
GUARD_EXAMPLES = (
    ("A write", "delete from marts.fct_sales_line where is_voided"),
    ("Two statements", "select 1; drop table marts.dim_branch"),
    ("A table outside the marts", "select * from raw.sale limit 5"),
    ("A file on disk", "select * from read_csv('C:/Users/someone/secrets.csv')"),
)

# How each variant differs, in the order the page shows them.
VARIANT_ORDER = ("F", "A", "G", "B", "D")


def load_reports(results_dir: Path = RESULTS_DIR) -> list[dict[str, Any]]:
    """Reports that count: run at temperature 0 on a whole split."""
    reports = []
    for path in sorted(results_dir.glob("*.json")):
        if path.name == "corrections.json":
            continue
        report = json.loads(path.read_text(encoding="utf-8"))
        meta = report["meta"]
        if meta.get("temperature") != 0 or meta["split"] not in {"dev", "test"} or meta.get("stopped_early"):
            continue
        report["file"] = path.name
        reports.append(report)
    return reports


def load_corrections(results_dir: Path = RESULTS_DIR) -> dict[tuple[str, str], str]:
    """(report file, question id) -> reason, for answers a later-fixed gold answer marked wrong."""
    path = results_dir / "corrections.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        (report, item["question_id"]): item["reason"]
        for item in data["corrections"]
        for report in item["reports"]
    }


def summarize(reports: list[dict[str, Any]], corrections: dict[tuple[str, str], str]) -> list[dict[str, Any]]:
    """One entry per (set, split, variant), over all its runs."""
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for report in reports:
        meta = report["meta"]
        groups[(meta.get("set", "main"), meta["split"], meta["variant"])].append(report)

    results = []
    for (question_set, split, variant), runs in sorted(groups.items()):
        scored, corrected = [], []
        by_category: dict[str, Counter[str]] = defaultdict(Counter)
        business = Counter()
        failures: Counter[str] = Counter()
        stops: Counter[str] = Counter()
        for run in runs:
            scored.append(run["summary"]["overall"]["correct"])
            right = 0
            for record in run["records"]:
                ok = record["correct"] or (run["file"], record["id"]) in corrections
                right += ok
                by_category[record["category"]]["total"] += 1
                by_category[record["category"]]["correct"] += ok
                if "business_term" in record["tags"]:
                    business["total"] += 1
                    business["correct"] += ok
                if not ok:
                    failures[record["id"]] += 1
                stops[record["stop_reason"]] += 1
            corrected.append(right)
        questions = runs[0]["summary"]["overall"]["total"]
        answers = questions * len(runs)
        results.append(
            {
                "set": question_set,
                "split": split,
                "variant": variant,
                "questions": questions,
                "runs": len(runs),
                "correct_per_run_as_scored": scored,
                "correct_per_run": corrected,
                "answers": answers,
                "correct": sum(corrected),
                "accuracy": round(sum(corrected) / answers, 4),
                "by_category": {c: dict(v) for c, v in sorted(by_category.items())},
                "business_term": dict(business) if business else None,
                "failures": dict(sorted(failures.items())),
                "stop_reasons": dict(sorted(stops.items())),
                "mean_tool_calls": round(statistics.mean(r["summary"]["mean_tool_calls"] for r in runs), 2),
                "mean_tokens_per_question": round(statistics.mean(r["summary"]["mean_tokens_per_question"] for r in runs)),
                "latency_p50_seconds": round(statistics.median(r["summary"]["latency_p50"] for r in runs), 1),
                "reports": [r["file"] for r in runs],
            }
        )
    return results


def _shorten(text: str | None, limit: int = MAX_TEXT) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _step(call: dict[str, Any]) -> dict[str, Any]:
    arguments = call["arguments"] if isinstance(call["arguments"], dict) else {}
    step: dict[str, Any] = {"tool": call["name"]}
    if call["name"] == "run_sql":
        step["sql"] = arguments.get("sql", "")
    elif call["name"] == "describe_table":
        step["table"] = arguments.get("table", "")
    try:
        result = json.loads(call["result"]) if call["result"] else {}
    except json.JSONDecodeError:
        result = {}
    if call["error"]:
        step["error"] = _shorten(result.get("error") if isinstance(result, dict) and result.get("error") else call["error"], 400)
    elif call["name"] == "run_sql" and isinstance(result, dict) and "columns" in result:
        step["columns"] = result["columns"]
        step["rows"] = result["rows"][:MAX_ROWS_SHOWN]
        step["row_count"] = result.get("row_count", len(result["rows"]))
    elif call["name"] == "list_tables":
        tables = result.get("tables", result) if isinstance(result, dict) else result
        step["summary"] = f"{len(tables)} tables"
    elif call["name"] == "describe_table" and isinstance(result, dict):
        step["summary"] = f"{len(result.get('columns', []))} columns"
        if result.get("description"):
            step["description"] = _shorten(result["description"], 400)
    return step


def recorded_run(entry: dict[str, Any], questions: dict[str, Any], export_dir: Path = EXPORT_DIR) -> dict[str, Any]:
    question = questions[entry["question_id"]]
    if question.split != "dev":
        raise ValueError(f"{entry['id']}: {question.id} is held out and must not be published")
    lines = [json.loads(line) for line in (export_dir / "traces" / f"{entry['id']}.jsonl").read_text(encoding="utf-8").splitlines()]
    head, end = lines[0], lines[-1]
    if head["settings"]["question_id"] != question.id or head["settings"]["variant"] != entry["variant"]:
        raise ValueError(f"{entry['id']}: the trace is for {head['settings']['question_id']} / {head['settings']['variant']}")
    steps = []
    for turn in lines[1:-1]:
        for call in turn["tool_calls"]:
            if call["name"] != "answer":
                steps.append(_step(call))
    answer = end.get("answer") or {}
    return {
        "id": entry["id"],
        "title": entry["title"],
        "why": " ".join(entry["why"].split()),
        "variant": entry["variant"],
        "outcome": entry["outcome"],
        "question": question.question,
        "category": question.category,
        "steps": steps,
        "stop_reason": end["stop_reason"],
        "answer": {
            "text": _shorten(answer.get("text"), 1500),
            "sql": answer.get("sql") or "",
            "assumptions": answer.get("assumptions") or [],
            "cannot_answer": bool(answer.get("cannot_answer")),
        },
        "usage": end["usage"],
        "seconds": round(end["seconds"], 1),
    }


def guard_examples() -> list[dict[str, str]]:
    card = load_card()
    tables = frozenset(table["name"] for table in card["tables"])
    examples = []
    for label, sql in GUARD_EXAMPLES:
        try:
            validate(sql, tables=tables, catalog="pharmacy")
        except GuardError as error:
            examples.append({"label": label, "sql": sql, "message": str(error)})
        else:
            raise RuntimeError(f"the guard accepted an example it should refuse: {sql}")
    return examples


def variants() -> list[dict[str, Any]]:
    out = []
    for name in VARIANT_ORDER:
        variant = load_variant(name)
        out.append(
            {
                "name": variant.name,
                "description": variant.description,
                "documentation": variant.documentation,
                "domain_notes": variant.domain_notes,
                "describe_table": variant.describe_table,
            }
        )
    return out


def build() -> dict[str, Any]:
    reports = load_reports()
    corrections = load_corrections()
    questions = {q.id: q for path in SETS.values() for q in load_questions(path)}
    models = sorted({r["meta"]["model"] for r in reports})
    commits = sorted({r["meta"]["warehouse_commit"] for r in reports})
    entries = yaml.safe_load((EXPORT_DIR / "recorded_runs.yml").read_text(encoding="utf-8"))
    return {
        "schema_version": SCHEMA_VERSION,
        "evaluated_on": max(r["meta"]["date"] for r in reports),
        "models": models,
        "temperature": 0,
        "warehouse_commit": commits[0] if len(commits) == 1 else commits,
        "max_tool_calls": MAX_TOOL_CALLS,
        "question_sets": {
            name: {
                "questions": len(items := load_questions(path)),
                "dev": sum(q.split == "dev" for q in items),
                "test": sum(q.split == "test" for q in items),
            }
            for name, path in SETS.items()
        },
        "variants": variants(),
        "results": summarize(reports, corrections),
        "corrections": [
            {"question_id": qid, "report": report, "reason": reason} for (report, qid), reason in sorted(corrections.items())
        ],
        "recorded_runs": [recorded_run(entry, questions) for entry in entries],
        "guard_examples": guard_examples(),
        "limits": [
            "One model, one provider, three runs per cell.",
            "The questions were written by the author of the domain notes, who had seen the schema.",
            "Differences of one or two answers between variants are within run-to-run variation.",
            "Both held-out splits have been run and reported; further tuning needs new held-out questions.",
            "Cost was not recorded: no prices were configured.",
        ],
    }


def main() -> int:
    data = build()
    OUT_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    cells = len(data["results"])
    print(f"wrote {OUT_PATH.relative_to(ROOT)}: {cells} result cells, {len(data['recorded_runs'])} recorded runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
