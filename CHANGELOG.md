# Changelog

| Date | PR | Change | Spec / ADR |
| --- | --- | --- | --- |
| 2026-12-21 | – | Phase 1: SQL guard with a locked read-only connection, schema card, CI | [spec §6](docs/specs/text-to-sql-agent.md#6-guardrails), [§3](docs/specs/text-to-sql-agent.md#3-architecture) |
| 2026-12-21 | – | Project documentation foundation | [spec](docs/specs/text-to-sql-agent.md), ADRs [0001](docs/adr/0001-separate-repo-reading-the-warehouse-file.md), [0002](docs/adr/0002-english-only.md) |

## 2026-12-21 — Phase 1: SQL guard and schema card

### Added

- `agent/guard.py`: `Warehouse(path).run(sql)` is the only way to query the warehouse. The file is opened read-only with file and network access off and the configuration locked; the statement must be one `SELECT` over `marts` (checked on DuckDB's parse tree, not on the text); results are cut to 200 rows with the true count reported; queries are interrupted after 10 s.
- `tests/test_guard.py`: 88 cases, including 53 statements that must be refused (writes, several statements, DML behind comments, other schemas however they are quoted, file and string-to-SQL table functions, `ATTACH`, `COPY`, `SET`).
- `scripts/build_schema_card.py` and the generated `schema/marts.json` (12 tables, 177 columns, from warehouse commit `e323dbe`): grain, descriptions, foreign-key targets and categorical value lists, all read from dbt.
- `.github/workflows/ci.yml`: unit tests on push and pull request, with no secrets. Not yet run: the repo has no remote.
- `pyproject.toml` and `uv.lock` (DuckDB, pytest).

### Changed

- Spec §3 and §6 record what the implementation found: DuckDB's `lock_configuration` does not lock the search path, so the statement check is the control for other schemas; and only 31 of 177 warehouse columns have a description in dbt.
- Roadmap: phase 1 done. `README.md` and `CLAUDE.md` describe the code that now exists.

## 2026-12-21 — Documentation foundation

### Added

- Draft spec for the text-to-SQL agent: goal, tools, grounding, guardrails, evaluation set and scoring, variants A–E, phases and done criteria. It includes the format of the business glossary (`semantic/glossary.yml`: metrics and terms), a lightweight semantic layer measured as variant E instead of a formal ontology.
- ADR 0001 (a separate repo that reads the warehouse file) and ADR 0002 (English only).
- Roadmap, document map, `README.md`, `CLAUDE.md` and `.gitignore`.

No code yet.
