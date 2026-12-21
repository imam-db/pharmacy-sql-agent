"""Traces: one JSONL file per run, the raw material for debugging, the evaluation and the results page.

Format (trace_version 1), one JSON object per line:

    {"type": "run",  "trace_version": 1, "started_at", "question", "model", "settings": {...}}
    {"type": "turn", "index", "content", "seconds", "usage": {...},
     "tool_calls": [{"id", "name", "arguments", "result", "error", "seconds"}]}
    {"type": "end",  "stop_reason", "answer": {"text", "sql", "assumptions", "cannot_answer"},
     "row_count", "tool_calls", "usage": {...}, "seconds", "cost"}

`result` is the exact string the model saw. `usage` is {"input_tokens", "output_tokens",
"cached_tokens"}. `cost` is null when no prices were configured. Traces hold synthetic
warehouse data only; the API key and the system prompt are never written.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agent.loop import RunResult
from agent.usage import Prices

TRACE_VERSION = 1


def trace_lines(
    run: RunResult,
    *,
    started_at: dt.datetime,
    settings: dict[str, Any] | None = None,
    prices: Prices | None = None,
) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = [
        {
            "type": "run",
            "trace_version": TRACE_VERSION,
            "started_at": started_at.astimezone(dt.UTC).isoformat(timespec="seconds"),
            "question": run.question,
            "model": run.model,
            "settings": settings or {},
        }
    ]
    for turn in run.turns:
        lines.append(
            {
                "type": "turn",
                "index": turn.index,
                "content": turn.content,
                "seconds": round(turn.seconds, 3),
                "usage": asdict(turn.usage),
                "tool_calls": [
                    {
                        "id": step.id,
                        "name": step.name,
                        "arguments": step.arguments,
                        "result": step.result,
                        "error": step.error,
                        "seconds": round(step.seconds, 3),
                    }
                    for step in turn.tool_steps
                ],
            }
        )
    answer = run.answer
    lines.append(
        {
            "type": "end",
            "stop_reason": run.stop_reason,
            "answer": None
            if answer is None
            else {
                "text": answer.text,
                "sql": answer.sql,
                "assumptions": list(answer.assumptions),
                "cannot_answer": answer.cannot_answer,
            },
            "row_count": None if run.result is None else run.result.row_count,
            "tool_calls": run.tool_calls,
            "usage": asdict(run.usage),
            "seconds": round(run.seconds, 3),
            "cost": None if prices is None else round(prices.cost(run.usage), 6),
        }
    )
    return lines


def write_trace(
    run: RunResult,
    directory: str | Path,
    *,
    started_at: dt.datetime | None = None,
    settings: dict[str, Any] | None = None,
    prices: Prices | None = None,
) -> Path:
    started_at = started_at or dt.datetime.now(dt.UTC)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = started_at.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"{stamp}-{uuid.uuid4().hex[:8]}.jsonl"
    lines = trace_lines(run, started_at=started_at, settings=settings, prices=prices)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for line in lines:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    return path
