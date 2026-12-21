"""Load and validate the evaluation set (evals/questions.yml)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from evals.score import MODES

QUESTIONS_PATH = Path(__file__).resolve().parent / "questions.yml"
# Named question sets. "hard" was added when "main" reached its ceiling (spec §7).
SETS = {"main": QUESTIONS_PATH, "hard": QUESTIONS_PATH.with_name("questions_hard.yml")}
CATEGORIES = ("single", "join", "scd2", "snapshot", "accumulating", "time", "unanswerable", "ambiguous")
SPLITS = ("dev", "test")
FIELDS = {"id", "category", "split", "compare", "question", "gold_sql", "tags", "notes"}


@dataclass(frozen=True)
class Question:
    id: str
    category: str
    split: str
    question: str
    gold_sql: tuple[str, ...] = ()  # empty for unanswerable; several for ambiguous
    compare: str | None = None
    tags: tuple[str, ...] = ()
    notes: str = ""

    @property
    def answerable(self) -> bool:
        return self.category != "unanswerable"


def load_questions(path: str | Path = QUESTIONS_PATH) -> list[Question]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("questions.yml must be a list of questions")
    questions = [_parse(entry) for entry in raw]
    ids = [q.id for q in questions]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"duplicate question ids: {', '.join(duplicates)}")
    return questions


def _parse(entry: Any) -> Question:
    if not isinstance(entry, dict):
        raise ValueError(f"a question must be a mapping, got {entry!r}")
    name = entry.get("id", "<no id>")
    unknown = set(entry) - FIELDS
    if unknown:
        raise ValueError(f"{name}: unknown fields {sorted(unknown)}")
    for field in ("id", "category", "split", "question"):
        if not isinstance(entry.get(field), str) or not entry[field].strip():
            raise ValueError(f"{name}: `{field}` is required")
    if entry["category"] not in CATEGORIES:
        raise ValueError(f"{name}: unknown category {entry['category']!r}")
    if entry["split"] not in SPLITS:
        raise ValueError(f"{name}: split must be one of {SPLITS}")

    gold = entry.get("gold_sql")
    gold_sql = tuple(s.strip() for s in ([gold] if isinstance(gold, str) else gold or []))
    compare = entry.get("compare")
    if entry["category"] == "unanswerable":
        if gold_sql or compare:
            raise ValueError(f"{name}: an unanswerable question has no gold_sql and no compare")
    else:
        if not gold_sql or not all(gold_sql):
            raise ValueError(f"{name}: gold_sql is required")
        if compare not in MODES:
            raise ValueError(f"{name}: compare must be one of {MODES}")
        # A `first` question may list several ways to name the same winner (a code, a name).
        if len(gold_sql) > 1 and entry["category"] != "ambiguous" and compare != "first":
            raise ValueError(f"{name}: only ambiguous or `first` questions may have several gold queries")
        if entry["category"] == "ambiguous" and len(gold_sql) < 2:
            raise ValueError(f"{name}: an ambiguous question needs at least two accepted readings")
    return Question(
        id=entry["id"],
        category=entry["category"],
        split=entry["split"],
        question=entry["question"].strip(),
        gold_sql=gold_sql,
        compare=compare,
        tags=tuple(entry.get("tags") or ()),
        notes=(entry.get("notes") or "").strip(),
    )
