"""Compare the result of the agent's SQL with the result of the gold SQL (spec §7).

A question is correct or it is not. The rules:

- column names and column order are ignored
- row order matters only in `ordered` mode
- numbers match within a relative tolerance of 1e-9, whatever their type (int, float, Decimal).
  Both results come from the same file, so only floating-point noise needs forgiving; a looser
  tolerance would accept a total of billions of rupiah that is missing one small sale
- the agent may return extra columns, as long as every gold column is there
- a date equals its yyyymmdd key (2025-12-25 and 20251225): the warehouse has both for every
  date, and a question asking for "the date" is answered by either
- `scalar`: the gold result is one value; the agent's result must be one row that contains it
- `first`: for "which one is highest" questions. The gold result is one value; the agent's
  first row must contain it, so a full ranking with the winner on top is correct too

The agent's columns are matched to the gold columns by their values, since names are free.
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal
from typing import Any

REL_TOL = 1e-9
ABS_TOL = 1e-9
MODES = ("set", "ordered", "scalar", "first")

Rows = list[tuple[Any, ...]]


class _Date:
    """A calendar date, held as its yyyymmdd key."""

    __slots__ = ("key",)

    def __init__(self, key: int) -> None:
        self.key = key


def results_match(gold: Rows, got: Rows, *, mode: str) -> bool:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
    gold = [tuple(_normalize(value) for value in row) for row in gold]
    got = [tuple(_normalize(value) for value in row) for row in got]

    if mode in {"scalar", "first"}:
        if len(gold) != 1 or len(gold[0]) != 1:
            raise ValueError(f"{mode} mode needs a gold result of exactly one row and one column")
        if not got or (mode == "scalar" and len(got) != 1):
            return False
        return any(_same(gold[0][0], value) for value in got[0])

    if len(gold) != len(got):
        return False
    if not gold:
        return True
    gold_width, got_width = len(gold[0]), len(got[0])
    if got_width < gold_width:
        return False
    if mode == "set":
        gold = sorted(gold, key=_row_key)

    gold_columns = [[row[i] for row in gold] for i in range(gold_width)]
    got_columns = [[row[j] for row in got] for j in range(got_width)]
    # A gold column can only map to an agent column that holds the same values.
    candidates = [
        [j for j in range(got_width) if _same_values(gold_columns[i], got_columns[j], ordered=mode == "ordered")]
        for i in range(gold_width)
    ]
    if any(not options for options in candidates):
        return False

    for mapping in _assignments(candidates):
        projected = [tuple(row[j] for j in mapping) for row in got]
        if mode == "set":
            projected = sorted(projected, key=_row_key)
        if all(_same_row(a, b) for a, b in zip(gold, projected, strict=True)):
            return True
    return False


def _assignments(candidates: list[list[int]], limit: int = 5_000):
    """Every way to give each gold column its own agent column, most constrained first."""
    order = sorted(range(len(candidates)), key=lambda i: len(candidates[i]))
    chosen: dict[int, int] = {}
    produced = 0

    def walk(position: int):
        nonlocal produced
        if produced >= limit:
            return
        if position == len(order):
            produced += 1
            yield [chosen[i] for i in range(len(candidates))]
            return
        column = order[position]
        for option in candidates[column]:
            if option not in chosen.values():
                chosen[column] = option
                yield from walk(position + 1)
                del chosen[column]

    yield from walk(0)


def _normalize(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
        return None if math.isnan(number) else number
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None).isoformat() if value.tzinfo is None else value.astimezone(dt.UTC).isoformat()
    if isinstance(value, dt.date):
        return _Date(value.year * 10_000 + value.month * 100 + value.day)
    if isinstance(value, dt.time):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return tuple(_normalize(item) for item in value)
    return str(value)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, _Date) or isinstance(b, _Date):
        # A date matches the same date, or the integer key of that date.
        return _date_key(a) is not None and _date_key(a) == _date_key(b)
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    if isinstance(a, tuple) and isinstance(b, tuple):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    return type(a) is type(b) and a == b


def _date_key(value: Any) -> int | None:
    if isinstance(value, _Date):
        return value.key
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _same_row(a: tuple[Any, ...], b: tuple[Any, ...]) -> bool:
    return all(_same(x, y) for x, y in zip(a, b, strict=True))


def _same_values(a: list[Any], b: list[Any], *, ordered: bool) -> bool:
    if not ordered:
        a, b = sorted(a, key=_value_key), sorted(b, key=_value_key)
    return all(_same(x, y) for x, y in zip(a, b, strict=True))


def _value_key(value: Any) -> tuple[int, Any]:
    """A total order over mixed values. Numbers are rounded so near-equal ones sort together."""
    if value is None:
        return (0, 0)
    if isinstance(value, bool):
        return (1, value)
    if isinstance(value, _Date):
        return (2, float(value.key))  # sorts with its integer key
    if isinstance(value, float):
        return (2, float(f"{value:.9g}"))
    if isinstance(value, str):
        return (3, value)
    return (4, repr(value))


def _row_key(row: tuple[Any, ...]) -> tuple[tuple[int, Any], ...]:
    return tuple(_value_key(value) for value in row)
