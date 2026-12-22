# Changelog

| Date | PR | Change | Spec / ADR |
| --- | --- | --- | --- |
| 2026-12-22 | [#4](https://github.com/imam-db/pharmacy-sql-agent/pull/4) | Roadmap: the demo's form and launch rows brought up to date; retrieval and an MCP server are the next project, in its own repository. Document map: the live demo is no longer a draft | – |
| 2026-12-22 | [#5](https://github.com/imam-db/pharmacy-sql-agent/pull/5) | The repository can be installed from git by another project: build configuration, the schema card travels inside `agent`, CI builds and installs the wheel. Nothing changes for running it here or for the demo | [ADR 0007](docs/adr/0007-installable-from-git-run-from-the-checkout.md) |
| 2026-12-21 | – | Docs: the demo is live; first real question answered end to end from the owner's browser. Turnstile does not pass in an automated browser, so this check is done by hand | [spec](docs/specs/live-demo.md) |
| 2026-12-21 | – | `preview_urls: false`: per-version URLs would keep an open version reachable after the kill switch is closed | [spec §4.3](docs/specs/live-demo.md) |
| 2026-12-21 | – | Demo opened: `DEMO_OPEN` is `true`. Merging this deploys it | [spec §10](docs/specs/live-demo.md) |
| 2026-12-21 | – | First deploy: the repo is connected to Workers Builds (pushes to `main` now deploy); Worker live at `https://pharmacy-sql-agent-demo.imam0067.workers.dev` with the demo closed; image built. Container not started yet | [spec §10](docs/specs/live-demo.md) |
| 2026-12-21 | [#1](https://github.com/imam-db/pharmacy-sql-agent/pull/1) | Live demo, steps 3 and 4: `Dockerfile`, front door Worker with a Durable Object that owns the container; host is Cloudflare Containers (ADR 0006). Not deployed | [spec §4.3](docs/specs/live-demo.md), [ADR 0006](docs/adr/0006-the-demo-runs-on-cloudflare-containers.md) |
| 2026-12-21 | [#1](https://github.com/imam-db/pharmacy-sql-agent/pull/1) | Live demo spec: hosts compared (Cloud Run, Cloudflare Containers, Fly.io); Cloud Run proposed | [spec §12.1](docs/specs/live-demo.md) |
| 2026-12-21 | [#1](https://github.com/imam-db/pharmacy-sql-agent/pull/1) | Live demo, step 2: `service/` runs the agent on one question and streams its steps; ADR 0005; 278 tests | [spec](docs/specs/live-demo.md), [ADR 0005](docs/adr/0005-a-demo-service-that-runs-the-evaluated-agent.md) |
| 2026-12-21 | [#1](https://github.com/imam-db/pharmacy-sql-agent/pull/1) | Spec (draft) for a live demo; roadmap: phase 5 done, the page and the portfolio card are live | [spec](docs/specs/live-demo.md) |
| 2026-12-21 | – | Export: `version` renamed to `schema_version: "1.0"` | [ADR 0004](docs/adr/0004-results-page-on-the-warehouse-site.md) |
| 2026-12-21 | – | ADR 0004: the results page lives on warehouse.vvizh.com | [ADR 0004](docs/adr/0004-results-page-on-the-warehouse-site.md) |
| 2026-12-21 | – | Repository published; first CI run passes | – |
| 2026-12-21 | – | Phase 5, first part: results export and README with results and failure analysis | [spec §10](docs/specs/text-to-sql-agent.md#10-phases) |
| 2026-12-21 | – | Hard held-out split, five variants; one gold answer corrected | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation) |
| 2026-12-21 | – | Variants F and G: the schema card without the dbt documentation | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation) |
| 2026-12-21 | – | Hard set, dev split, variants A, B, D, three runs each | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation) |
| 2026-12-21 | – | Hard question set: 28 questions, `--set hard` | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation) |
| 2026-12-21 | – | Held-out split, variants A, B, D, three runs each: 19/19 everywhere | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation) |
| 2026-12-21 | – | Variant D, three dev runs: 31, 30, 31 of 31 | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation) |
| 2026-12-21 | – | Variants A and B, three dev runs each at temperature 0; reports record the temperature | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation) |
| 2026-12-21 | – | Second dev run; scorer accepts a date key for a date; one question reworded | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation), [report](evals/results/20261221T060447Z-B-dev.md) |
| 2026-12-21 | – | First evaluation run against a real model: variant B, dev split, 28/31 | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation), [report](evals/results/20261221T055103Z-B-dev.md) |
| 2026-12-21 | – | Phase 3: evaluation set, scorer, runner; guard fix for two connections | [spec §7](docs/specs/text-to-sql-agent.md#7-evaluation) |
| 2026-12-21 | – | Phase 2: tools, agent loop, provider-neutral client, CLI, traces | [spec §4](docs/specs/text-to-sql-agent.md#4-tools), [ADR 0003](docs/adr/0003-provider-neutral-llm-interface.md) |
| 2026-12-21 | – | Decision: provider-neutral LLM interface | [ADR 0003](docs/adr/0003-provider-neutral-llm-interface.md) |
| 2026-12-21 | – | Spec: a static results page joins phase 5 | [spec §10](docs/specs/text-to-sql-agent.md#10-phases) |
| 2026-12-21 | – | Phase 1: SQL guard with a locked read-only connection, schema card, CI | [spec §6](docs/specs/text-to-sql-agent.md#6-guardrails), [§3](docs/specs/text-to-sql-agent.md#3-architecture) |
| 2026-12-21 | – | Project documentation foundation | [spec](docs/specs/text-to-sql-agent.md), ADRs [0001](docs/adr/0001-separate-repo-reading-the-warehouse-file.md), [0002](docs/adr/0002-english-only.md) |

## 2026-12-21 — Front door and image

### Added

- `frontdoor/`: the Cloudflare Worker in front of the demo. In order: kill switch (`DEMO_OPEN`, closed unless exactly `true`), origin, request body, Turnstile, five questions per visitor per day, 100 per day in total, then the service. A refusal is a normal response with a message the page can show.
- A Durable Object, `Demo`, keeps the counters and owns the container. The container has no address of its own. The shared secret is made at each container start.
- `Dockerfile` and `.dockerignore`: the service with the marts file, downloaded at build time and pinned by checksum. Runs as a non-root user.
- `wrangler.jsonc`, `package.json`: Wrangler, TypeScript and Vitest for the Worker only. `npm test` (28 tests), `npm run typecheck`. CI runs both.
- ADR 0006: Cloudflare Containers as the host, chosen by the owner over the proposed Cloud Run.

### Not done

- Nothing is deployed and the image was never built: the owner's laptop has no Docker, so the first build is on Workers Builds. Starting the container and streaming through the Durable Object are untested until then.
- The marts file the image downloads was published the same day as pharmacy-warehouse release [`marts-v1`](https://github.com/imam-db/pharmacy-warehouse/releases/tag/marts-v1); the public download matches the pinned checksum.

## 2026-12-21 — Demo service

### Added

- `service/`: an HTTP service for the live demo. `POST /ask` runs the agent on one question and streams `step`, `answer` or `error`, and `usage` as server-sent events; `GET /health`. Standard library only. Start it locally with `python -m service --local`.
- The loop is unchanged: the service wraps the toolbox to report steps and the model client to enforce a 60-second deadline. It runs variant D with a 60,000-token budget, questions of at most 300 characters, and at most two requests at once.
- A shared secret is required unless started with `--local`, which listens on 127.0.0.1 only. Errors shown to a visitor come from a fixed list: nothing from the provider, the file system or a traceback. The log has counts and no question text.
- `agent/steps.py`: step shaping shared by the export and the service. The export's output is byte for byte the same.
- ADR 0005: the service runs the evaluated agent on the server; SQL in the browser was rejected.
- `tests/test_service.py`: 28 tests with a scripted model, over real sockets for the HTTP part.

### Not done

- Run against a real model once, locally (one question: one tool call, 8,845 tokens, 7.0 seconds). Not deployed, no front door, no form on the page. The host, the budget, storing questions and the challenge are still the owner's to decide (spec §12).

## 2026-12-21 — Spec for a live demo

### Added

- `docs/specs/live-demo.md` (draft): a form on the agent page that runs the agent on a visitor's question. It proposes a service that runs the evaluated agent unchanged behind a front door with a challenge, per-visitor limits, a daily budget and a kill switch, and lists the decisions the owner has to make first. Nothing is built.

### Changed

- Roadmap: phase 5 is done. The results page is live at warehouse.vvizh.com/pharmacy/agent/ and the portfolio card is on vvizh.com.
- Agent spec §10 points at the live page.

## 2026-12-21 — Export version key

### Changed

- `export/agent.json` carries `schema_version: "1.0"` instead of `version: 1`, the key and form the warehouse site already uses for case data. Nothing else in the file changed.

## 2026-12-21 — ADR 0004

### Added

- `docs/adr/0004-results-page-on-the-warehouse-site.md`: the results page is built by the vvizh-warehouse site at `/pharmacy/agent/` from a vendored copy of `export/agent.json`. This repo's part ends at the export.

### Changed

- Spec §12: two open decisions marked as settled.

## 2026-12-21 — Repository published

### Changed

- The repository is public at https://github.com/imam-db/pharmacy-sql-agent. The CI workflow ran there for the first time and passed (250 tests, no key and no warehouse file).
- Roadmap: the results page is planned for warehouse.vvizh.com; phase 1 no longer says CI has not run.

## 2026-12-21 — Results export and README

### Added

- `scripts/export_site.py` and `export/agent.json` (contract version 1): results per set, split and variant over all runs, corrections, nine recorded runs and four refused statements. Built from committed files only.
- `export/recorded_runs.yml` and `export/traces/`: the runs shown, from development questions only.
- `evals/results/corrections.json`: the 13 answers the first gold answer of `hard-accumulating-03` marked wrong.
- `tests/test_export.py`: nine tests (250 in total), among them that the committed export is current and that no held-out question text is in it.

### Changed

- `README.md` rewritten around the results: the variants, held-out accuracy, where the agent fails and the limits of the numbers.
- Spec §10 records how the export is built and where it differs from the plan.

### Not done

- The results page itself and the portfolio card. Variants C and E.

## 2026-12-21 — Hard held-out split

### Added

- Fifteen reports in `evals/results/` (`*-hard-test`): variants A, B, D, F and G, three runs each, on the 14 held-out hard questions.

### Fixed

- `hard-accumulating-03` accepted the supplier's code but not its name, and marked 13 right answers wrong. It now accepts both. The reports are left as scored; the spec gives the scored and the corrected counts.

### Changed

- A question with `compare: first` may list several gold queries that name the same winner.

### Found

- Corrected, over 42 answers per variant: F 79%, A 90%, G 95%, B 98%, D 100%. The gap between F and the rest is the only one large enough to rely on.
- "Last month" was read as the wrong month in two of three runs of G, which has the note that says otherwise.

## 2026-12-21 — Variants F and G

### Added

- `agent.schema.strip_documentation` and the variant setting `documentation: false`: the schema card keeps table names, column names and types only.
- `evals/variants/F.yml` (no documentation, no notes) and `G.yml` (no documentation, with notes). One new test (241 in total).
- Twelve reports in `evals/results/`: F scores 28, 29, 28 of 31 on the main dev split and 12, 13, 11 of 14 on the hard one; G scores 31, 30, 31 and 14, 14, 14.

### Changed

- `render_card` no longer prints an empty line for a table without a summary.

### Found

- Without documentation and notes the agent works out the SCD2 structure from the data but reaches the 8-tool-call limit before answering, and then declines to guess. The domain notes alone make up for the missing documentation.

## 2026-12-21 — Hard set, dev split

### Added

- Nine reports in `evals/results/` (`*-hard-dev`): variant A scores 13, 13 and 12 of 14; B 14, 13 and 14; D 14 three times. About a third more tool calls and tokens per question than the first set.

### Found

- The hard set does not separate the variants on accuracy either. The one stable difference: without the domain notes, "last month" is read as December.
- No prompt change was made from these runs. The hard held-out split has not been run.

## 2026-12-21 — Hard question set

### Added

- `evals/questions_hard.yml`: 28 harder questions (14 dev, 14 held out) with gold SQL verified on the warehouse: period comparisons, shares, rankings inside groups, changes between dimension versions, averages of daily totals.
- `python -m evals.run --set hard`; reports from it are named `<time>-<variant>-hard-<split>`, and the report records the set.
- Three tests for the hard set (240 in total).

### Checked

- 30 plausible wrong queries scored against the gold results: 29 rejected; one gives the same number as the right query in this data and is noted on the question.

### Not done

- The hard set has not been run against a model.

## 2026-12-21 — Held-out split

### Added

- Nine reports in `evals/results/` (`*-A-test`, `*-B-test`, `*-D-test`): 19 of 19 in every run of every variant, at temperature 0 with `deepseek-v4.1-flash-1017`. Prompt, scorer and questions were frozen at `f9c0482`.

### Found

- The evaluation is at its ceiling: it shows the agent works on questions of this kind and cannot rank the variants on accuracy. They differ in tool calls only (A 4.2, B 3.3, D 2.8 per question).
- Leniency check after the fact: no answer is accepted against another question's gold result, none is empty, both unanswerable questions were refused.
- The held-out split is now used; harder questions will need a new one.

## 2026-12-21 — Variant D, three runs

### Added

- Three reports in `evals/results/` (`20261221T08*-D-dev`): 31, 30 and 31 of 31, with 3.0 tool calls per question against B's 3.6 and about the same tokens.

### Found

- `describe_table` does not pay for itself on a 12-table warehouse. The one failure answered an unanswerable question (competitor prices) with the pharmacy's own prices.
- Correction: variant D keeps the warehouse's dbt descriptions (in the prompt), so no variant yet measures the agent without them.
- The dev split no longer separates variants A, B and D with this model.

## 2026-12-21 — Variants A and B, three runs each

### Added

- Six reports in `evals/results/` (`20261221T08*-A-dev`, `-B-dev`): variant A scores 30, 30 and 29 of 31; variant B scores 31 three times. Temperature 0, `deepseek-v4.1-flash-1017`.
- Reports now record the temperature (or say the provider's default was used).

### Found

- The domain notes are worth one question on this split ("last month"). Variant A already reads most of the modelling rules from the warehouse's dbt descriptions through `describe_table`.
- The dev split is saturated and has been tuned on; the held-out split has not been run.

## 2026-12-21 — Second run, scorer and question fixes

### Added

- `evals/results/20261221T060447Z-B-dev.md` and `.json`: variant B on the dev split again, after two prompt rules. 28 of 31 as scored at the time, 29 of 31 with the scorer fix below.

### Changed

- Prompt: no rounding or formatting of numbers in the final SQL; "today" is the last day with data even when it ends a month.
- `evals/questions.yml`: `scd2-05` now says deleted accounts do not count (gold 259, was 263). The first wording allowed both readings.

### Fixed

- `evals/score.py`: a date now equals its yyyymmdd key. An answer that returned `date_key` where the gold query returned `date_day` was marked wrong.

### Found

- The two runs fail on different questions (three and three, one in common): run-to-run variation is at least two questions in 31. One failure is a real model error: its stated assumption named November and its SQL filtered on December.

## 2026-12-21 — First run against a real model

### Added

- `evals/results/20261221T055103Z-B-dev.md` and `.json`: variant B on the dev split with `deepseek-v4.1-flash-1017`. 28 of 31 correct (90%), no SQL errors, 3.8 tool calls and about 14,300 tokens per question, p50 latency 9.6 s. Cost not recorded (no prices configured).

### Changed

- The `answer` tool and the system prompt now say the final SQL must return only what was asked (one row for one number), after a smoke test in which the model handed in a breakdown as its final query.
- Spec §4 and §7 record the run, its three failures (two rounded results, one reading of "last month") and the limits of the number. Roadmap: phase 4 in progress.

### Not done

- Variants A, C, D and E and the held-out split have not been run. The three failures have not been acted on.

## 2026-12-21 — Phase 3: the evaluation

### Added

- `evals/questions.yml`: 50 questions in 8 categories (31 dev, 19 held out, 13 using a business term), each with gold SQL verified on the seed-42 warehouse. `evals/questions.py` validates the file.
- `evals/score.py`: compares result sets with columns matched by value, in four modes (`set`, `ordered`, `scalar`, `first`).
- `evals/run.py`: the runner, with grading, token and cost caps, a summary (accuracy overall, per category, per split and on business-term questions; SQL error and recovery rates; tokens, cost, latency) and a markdown and JSON report. `--dry-run` checks the gold SQL without a model.
- `evals/variants/A.yml` to `D.yml`.
- 54 new tests (236 in total). New dependencies: `pyyaml`, `tzdata`.

### Fixed

- A second `Warehouse` on the same file failed to open: DuckDB shares one database instance per file in a process, and the first connection had already locked the configuration. The lock-down is now applied once as global settings, inherited by later connections, and read back before the connection is used.
- Reading a `timestamptz` column failed on Windows (no time zone database). `tzdata` is now a dependency, and the session time zone is pinned to `Asia/Jakarta`, so casting a timestamp to a date no longer depends on the machine.

### Changed

- Spec §7: number tolerance tightened from 1e-6 to 1e-9 (the looser one would accept a yearly total missing one small sale); new compare mode `first` for "which one is highest" questions; report file names carry the time and the split.
- Roadmap: phase 3 done. `README.md`, `CLAUDE.md` and `.env.example` cover the evaluation.

### Not verified

- No evaluation has been run against a real model; there are no accuracy numbers yet.

## 2026-12-21 — Phase 2: the agent

### Added

- `agent/loop.py`: `run_agent`, the hand-written think, act, observe loop, with a tool-call cap, a turn limit, a token budget and six stop reasons. The final answer is an `answer` tool call that is validated in code and whose SQL must run through the guard.
- `agent/tools.py`: `list_tables`, `describe_table` (with the distinct values of low-cardinality text columns) and `run_sql` (JSON results cut to fit, errors returned as results).
- `agent/llm.py`: the `LLMClient` interface and an OpenAI-compatible HTTP client configured by `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`, with retries and backoff. New dependency: `httpx`.
- `agent/prompts.py`: the system prompt in layers (role, schema card, domain notes, glossary). The domain notes were checked against the warehouse: the central warehouse is `branch_type = 'warehouse'`, `member_key = '-1'` is the non-member row, sales cover 2025.
- `agent/schema.py`, `agent/usage.py`, `agent/trace.py`: schema card rendering, token and cost accounting from configured prices, one JSONL trace per run (format version 1).
- `python -m agent "question"`: the CLI, with `--steps`, `--json` and the variant switches `--no-domain-notes` and `--no-describe`. `.env.example` lists the settings.
- 85 new tests (182 in total), all without network: the loop against a scripted model, the client against a mock HTTP transport, tools, prompts, traces and the CLI.

### Changed

- Spec §4 records the implementation; roadmap: phase 2 done. `README.md` and `CLAUDE.md` show how to run the agent.

### Not verified

- No real provider has been called. The loop and tools were exercised on the real warehouse file with a scripted model only.

## 2026-12-21 — Provider-neutral LLM interface

### Added

- ADR 0003: the loop depends on its own `LLMClient` interface; the first client speaks the OpenAI-compatible Chat Completions format over HTTP and is configured by `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`. No vendor SDK, no agent framework.

### Changed

- Spec: `agent/llm.py` added to the layout; the final answer is a validated `answer` tool call; prices live in the variant files; §12 no longer recommends a provider, and "which provider and models for the evaluation" is the open decision, due before phase 4. The "no framework" row is closed by ADR 0003.

## 2026-12-21 — Spec: static results page

### Changed

- Spec §10: phase 5 now includes a static results page. It shows the variant comparison and hand-picked recorded runs (steps, SQL, answer, usage), replayed from a generated `export/agent.json`; it makes no LLM call and runs no SQL. Agent runs therefore write a trace, whose format is defined in phase 2.
- Spec §11 has a done criterion for the page, §12 a new open decision (where the page lives; recommended: warehouse.vvizh.com), and §13 narrows "web interface" to a live demo, which stays out of scope.
- Roadmap: phase 5 scope updated.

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
