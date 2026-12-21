# 0001. A separate repo that reads the warehouse file

- Status: Accepted
- Date: 2026-12-21

## Context

The text-to-SQL agent answers questions from the star schema built by [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse). It could live inside that repo or in its own. The warehouse repo is a finished data modelling showcase with a deterministic build, CI that needs no secrets, and no LLM dependency.

## Decision

The agent lives in its own repo, `pharmacy-sql-agent`. It depends on the warehouse through two read-only inputs:

1. the DuckDB file built by the warehouse repo, located by `PHARMACY_DUCKDB_PATH`
2. a schema card (`schema/marts.json`) generated from the warehouse's dbt `manifest.json` and committed here, with the warehouse commit it came from

The agent never writes to the warehouse file and never imports code from the warehouse repo.

## Options considered

- An `agent/` folder inside pharmacy-warehouse: one checkout and the schema is always in step, but it adds an LLM SDK, an API key and paid evaluation runs to a repo whose point is modelling and SQL, and it blurs two portfolio pieces into one.
- A git submodule of the warehouse: keeps versions pinned, but submodules are awkward and the agent only needs two artefacts, not the source.

## Consequences

- The warehouse repo stays as it is; this repo can be shown and judged on its own.
- The schema card can go stale. It records the warehouse commit, and a test checks that every table used by the gold SQL is in it; regenerating it is a manual step after the warehouse changes.
- Running the evaluation needs a local build of the warehouse (one year, seed 42). CI here cannot build it yet; see the open decision in the spec.
