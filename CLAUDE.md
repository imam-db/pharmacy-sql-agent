# pharmacy-sql-agent

Text-to-SQL agent over the `marts` schema of the sibling repo `../pharmacy-warehouse` (DuckDB + dbt). Full spec: `docs/specs/text-to-sql-agent.md`; phase status: `docs/roadmap.md`.

## Commands

- `uv sync` — install dependencies
- `uv run --env-file .env python -m agent "question" [--steps] [--json] [--no-domain-notes] [--no-describe]` — ask a question; needs `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` (see `.env.example`) and the warehouse file (`PHARMACY_DUCKDB_PATH`, default `../pharmacy-warehouse/data/pharmacy.duckdb`); writes a trace to `runs/`
- `uv run --env-file .env python -m evals.run --variant B [--split dev|test|all] [--ids ...] [--limit N] [--max-tokens N] [--max-cost X]` — run the evaluation (dev split by default; costs money); report in `evals/results/`, traces in `runs/`
- Variants: A schema card, B plus domain notes, C smaller model, D no `describe_table`, F no dbt documentation in the card, G is F plus domain notes (E, the glossary, is not written yet)
- `--set hard` selects the harder set (`evals/questions_hard.yml`); the default is `main` (`evals/questions.yml`). The `test` split of the main set has been run and reported: do not tune against it.
- `uv run python -m evals.run --dry-run --split all` — check every gold query against the warehouse, no model call
- `uv run python scripts/export_site.py` — rebuild `export/agent.json` from the committed reports (no model call, no database); a test fails if the committed file is stale
- `uv run --env-file .env python -m service --local` — the demo service on 127.0.0.1:8080 (`PORT` to change), no shared secret; `POST /ask` streams the agent's steps. A real question spends money. Deployed, it needs `DEMO_SHARED_SECRET` (spec `docs/specs/live-demo.md`, ADR 0005)
- `npm test`, `npm run typecheck` — the front door Worker (`frontdoor/`); needs `npm ci` once. the repo is connected to Workers Builds, so **every push to `main` builds the image and deploys the Worker**; `DEMO_OPEN` in `wrangler.jsonc` is the kill switch, and changing it is asked first
- `uv run pytest` — unit tests; no network, API key or warehouse file needed (they build a tiny DuckDB file)
- `uv run python scripts/build_schema_card.py [--warehouse-repo ../pharmacy-warehouse]` — regenerate `schema/marts.json` from the warehouse's dbt manifest and DuckDB file; run after the warehouse changes, and commit the result

## Structure

- `agent/guard.py` — the only way to query the warehouse: `Warehouse(path).run(sql)` validates, runs read-only, caps rows, times out
- `agent/loop.py` — `run_agent`: the whole think, act, observe loop, its caps and stop reasons
- `agent/tools.py` — tool definitions and handlers (`list_tables`, `describe_table`, `run_sql`; `answer` is handled by the loop)
- `agent/llm.py` — `LLMClient` interface and the OpenAI-compatible HTTP client (ADR 0003); no vendor SDK
- `agent/prompts.py` — system prompt layers; `DOMAIN_NOTES` must only state what was checked against the data
- `agent/schema.py`, `agent/usage.py`, `agent/trace.py`, `agent/__main__.py` — schema card rendering, token and cost accounting, JSONL traces, CLI
- `evals/questions.yml` — the evaluation set with gold SQL; `evals/score.py` — result comparison; `evals/run.py` — runner, grading, summary, report; `evals/variants/` — one file per variant; `evals/results/` — committed reports
- `scripts/build_schema_card.py` — builds the schema card
- `scripts/export_site.py` — builds `export/agent.json`, the data for the results page; `export/recorded_runs.yml` picks the runs shown and `export/traces/` holds their traces. Recorded runs use `dev` questions only
- `evals/results/corrections.json` — answers a later-fixed gold answer had marked wrong; reports are never edited
- `schema/marts.json` — generated; do not edit by hand
- `tests/` — pytest; `test_guard.py` holds the adversarial list (add a case for every new way around the guard); `fakes.py` is the scripted model used instead of a provider
- `service/` — the demo service: `core.py` (one question to events), `app.py` (HTTP), ADR 0005
- `frontdoor/` — the Cloudflare Worker and Durable Object in front of it: `src/gate.ts` (limits, pure), `src/index.ts`; `wrangler.jsonc` and `Dockerfile` at the root, ADR 0006
- `docs/` — spec, ADRs, roadmap

## Principles

- `agent` and `evals` can be installed from git by another repository at a pinned commit (ADR 0007): treat their module and function names, and the shape of the schema card, as an interface. `uv build --wheel` builds the package; here `uv sync` still installs dependencies only.
- The warehouse is read-only input (ADR 0001): never write to the DuckDB file, never import code from the warehouse repo.
- Guardrails live in code and have tests; the prompt only explains them.
- Tests and CI run without network or API key. The evaluation costs money and runs by hand.
- Prompts and domain notes must not quote questions from the held-out (`test`) split, and nothing is tuned against it: run `--split test` only for numbers that will be reported.
- A new or changed gold query is verified on the real warehouse before it is committed (`--dry-run`), and the trap it tests should give a different number from the naive query.
- The API key comes from the environment; `.env` is git-ignored. Never commit or log it.

## Documentation rules

- Everything is in English (ADR 0002). Data values stay Indonesian.
- Every commit that changes the repo updates `CHANGELOG.md` in the same commit.
- Decisions that are hard to undo get a new ADR in `docs/adr/` (accepted ADRs are not edited; write a new one and mark the old one "Superseded by NNNN").
- Medium or larger features get a spec in `docs/specs/` first; status in `docs/roadmap.md`.
- Map of the docs: `docs/README.md`.
