# pharmacy-sql-agent

Text-to-SQL agent over the `marts` schema of the sibling repo `../pharmacy-warehouse` (DuckDB + dbt). Full spec: `docs/specs/text-to-sql-agent.md`; phase status: `docs/roadmap.md`.

## Commands

- `uv sync` — install dependencies
- `uv run pytest` — unit tests; no network, API key or warehouse file needed (they build a tiny DuckDB file)
- `uv run python scripts/build_schema_card.py [--warehouse-repo ../pharmacy-warehouse]` — regenerate `schema/marts.json` from the warehouse's dbt manifest and DuckDB file; run after the warehouse changes, and commit the result

## Structure

- `agent/guard.py` — the only way to query the warehouse: `Warehouse(path).run(sql)` validates, runs read-only, caps rows, times out
- `scripts/build_schema_card.py` — builds the schema card
- `schema/marts.json` — generated; do not edit by hand
- `tests/` — pytest; `test_guard.py` holds the adversarial list (add a case for every new way around the guard)
- `docs/` — spec, ADRs, roadmap

## Principles

- The warehouse is read-only input (ADR 0001): never write to the DuckDB file, never import code from the warehouse repo.
- Guardrails live in code and have tests; the prompt only explains them.
- Tests and CI run without network or API key. The evaluation costs money and runs by hand.
- Prompts and domain notes must not quote questions from the held-out (`test`) split.
- The API key comes from the environment; `.env` is git-ignored. Never commit or log it.

## Documentation rules

- Everything is in English (ADR 0002). Data values stay Indonesian.
- Every commit that changes the repo updates `CHANGELOG.md` in the same commit.
- Decisions that are hard to undo get a new ADR in `docs/adr/` (accepted ADRs are not edited; write a new one and mark the old one "Superseded by NNNN").
- Medium or larger features get a spec in `docs/specs/` first; status in `docs/roadmap.md`.
- Map of the docs: `docs/README.md`.
