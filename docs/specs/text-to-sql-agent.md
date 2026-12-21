# Spec: Text-to-SQL agent over the pharmacy warehouse

Status: **Draft** · Created: 2026-12-21 · Related ADRs: [0001](../adr/0001-separate-repo-reading-the-warehouse-file.md), [0003](../adr/0003-provider-neutral-llm-interface.md)

## 1. Goal

A small, honest example of **AI engineering on top of a data warehouse**: an agent that takes a business question in plain language, writes SQL against the star schema of [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse), runs it read-only, and answers with the numbers and the SQL it used.

What it should show:

- a hand-written **agent loop** with tool calling (no framework hiding the loop)
- **grounding** in the real schema: table grain, column descriptions and the modelling traps of this warehouse
- **guardrails** enforced in code, not in the prompt: read-only, one statement, row cap, timeout, step cap
- an **evaluation set** with gold SQL, an automatic scorer and a held-out split
- **measured** results: accuracy per question category, tokens, cost and latency per question, compared across a few variants

Non-goals: a chat UI, a general "talk to any database" product, fine-tuning, retrieval over documents (that is the next project), or write access of any kind.

## 2. Why this warehouse

The warehouse is small (8 dimensions, 4 facts) but full of things a naive text-to-SQL system gets wrong. That makes the evaluation meaningful:

| Trap | What goes wrong without grounding |
| --- | --- |
| SCD2 dimensions (`dim_product`, `dim_member`, `dim_employee`) | joining on the natural key duplicates rows; using `is_current` when the question is about the past gives the wrong category or price |
| `fct_sales_line.is_voided` | revenue includes voided sales |
| `fct_stock_daily` is a periodic snapshot | summing `qty_on_hand` across days (a semi-additive measure) |
| `fct_purchase_order_line` is an accumulating snapshot | date keys of `-1` ("has not happened yet") treated as real dates |
| `-1` member key = non-member | member counts include the placeholder row |
| The central warehouse is a row in `dim_branch` | "per branch" answers include a location that sells nothing |
| Simulated clock (the data covers 2025) | "last month" resolved against today's real date |

The data is synthetic and the build is deterministic (same seed → identical warehouse), so gold answers never drift.

## 3. Architecture

```
question (CLI)
    │
    ▼
agent loop ──── LLM API (tool calling)
    │  tools
    ├── list_tables      → schema card (tables, grain, one-line description)
    ├── describe_table   → columns, types, descriptions, sample values
    └── run_sql          → guard → DuckDB (read-only) → rows or error
    │
    ▼
answer: text + final SQL + result table + usage (steps, tokens, cost, latency)
```

Inputs from the warehouse repo, both read-only ([ADR 0001](../adr/0001-separate-repo-reading-the-warehouse-file.md)):

1. the DuckDB file built there (`PHARMACY_DUCKDB_PATH`), schema `marts` only
2. the dbt `manifest.json`, from which `scripts/build_schema_card.py` generates `schema/marts.json`. The generated file is committed, together with the warehouse commit it was built from, so the agent and the tests run without a dbt install.

The card holds, per table: kind, grain and other dbt `meta`, the description, and per column the type (from the DuckDB file, since dbt does not record it), the description, the dimension a foreign key points to (dbt `relationships` tests) and the closed value list of a categorical column (dbt `accepted_values` tests).

Found while generating it (warehouse commit `e323dbe`): only 31 of 177 columns have a description in dbt. Most names explain themselves (`qty_on_hand`, `is_voided`), but this is a real limit on layer 1 of the grounding (§5). The fix belongs in the warehouse repo, where the descriptions live; whether it is needed is a question for the evaluation, not an assumption.

Layout:

```
agent/
  __main__.py      CLI: python -m agent "question"
  loop.py          the agent loop
  llm.py           LLMClient interface and the OpenAI-compatible HTTP client (ADR 0003)
  tools.py         tool definitions and handlers
  guard.py         SQL validation and the read-only connection
  schema.py        loads schema/marts.json, renders the schema card
  prompts.py       system prompt and domain notes
  usage.py         token and cost accounting
  trace.py         writes one JSONL trace per run
evals/
  questions.yml    the evaluation set
  run.py           python -m evals.run
  score.py         result comparison
  results/         one report per run (markdown + JSON), committed
export/agent.json  generated export for the static results page (§10)
schema/marts.json  generated schema card
semantic/
  glossary.yml     hand-written business meaning: metrics and terms (§5)
tests/             pytest, no network
```

## 4. Tools

| Tool | Input | Output |
| --- | --- | --- |
| `list_tables` | – | every `marts` table: name, kind (dimension / fact type), grain, description |
| `describe_table` | `table` | columns with type and description; for columns with ≤ 20 distinct values, the values |
| `run_sql` | `sql` | up to 200 rows as columns + rows, a `truncated` flag and the total row count; on failure, the guard or DuckDB error message |

Errors go back to the model as tool results so it can correct itself. The loop stops when the model answers without a tool call, or when a cap is hit (§6).

The final answer is structured, requested as a last tool call (`answer`) and validated in code, because the provider-neutral interface cannot rely on a vendor's schema enforcement: `answer` (text), `sql` (the one query the answer rests on), `assumptions` (list, e.g. "voided sales excluded"), and `cannot_answer` with a reason when the warehouse does not hold the data. The scorer reads `sql` and `cannot_answer`.

### Implementation (phase 2)

- **The loop** (`agent/loop.py`, one function, `run_agent`): the message list is the agent's only memory and lasts one question. Each turn the model either calls tools or stops; every tool call gets a result message, errors included, so the model can correct itself. This is the think, act, observe cycle (the ReAct pattern) written out by hand.
- **Stop reasons**: `answered`, `cannot_answer`, `step_cap`, `token_budget`, `no_answer` (the model replied with text twice instead of calling `answer`; it is reminded once) and `llm_error`. All but the first two count as failures in the evaluation.
- **Caps**: after 8 tool calls, further calls are refused with a message telling the model to answer; a second refused turn ends the run. A hard limit of `max_tool_calls + 4` turns stops a model that keeps sending invalid answers. The token budget (150,000 input + output tokens per question by default) is checked before every request.
- **The final answer** is the `answer` tool call: `answer` text, `sql`, `assumptions`, `cannot_answer`. It is validated in code, and the SQL is run through the guard before the answer is accepted, so an accepted answer always rests on a query that works. `answer` must be called alone, after the model has seen its results.
- **`describe_table`** adds the distinct values of text columns with at most 20 of them (read once per table), on top of the closed value lists from the schema card. That is how the model learns that drug classes are `bebas`, `keras` and so on before filtering.
- **`run_sql` results** are JSON with numbers as numbers and dates as ISO strings. A result is cut to the row cap and then to 20,000 characters, by halving the rows shown; `row_count` always states the true number.
- **Variants A, B and D** are switches on the prompt and the toolbox (`--no-domain-notes`, `--no-describe`); with `describe_table` off, the full schema goes into the prompt instead. Variant E's glossary is a parameter of the prompt builder, unused until phase 4.
- **The system prompt** is about 8,200 characters with key columns only and about 11,500 with every column.
- **The client** (`agent/llm.py`) retries 408, 409, 429 and 5xx responses and connection errors with exponential backoff, honours `Retry-After`, does not retry other 4xx responses, and treats missing usage fields as zero.
- **Traces** (`agent/trace.py`): one JSONL file per run in `runs/`; the format is documented in that module.

**Verified against one provider** (2026-12-21, an OpenAI-compatible endpoint): tool calling, parallel tool calls, the `answer` tool and cached-token reporting all work unchanged. Other providers remain untested.

## 5. Grounding

Four layers, each one a variant in the evaluation (§8) so its value is measured instead of assumed:

1. **Schema card** in the system prompt: all 12 tables with grain, key columns, and the dimension each foreign key points to (read from the dbt `relationships` tests, so join paths are never written by hand). It is small enough to send whole and is the same on every call, so providers that cache prompts automatically can cache it.
2. **Domain notes** in the system prompt: the traps in §2 written as rules ("exclude `is_voided` unless asked", "never sum `qty_on_hand` over dates", "today is the last `date_day` in `dim_date` that has sales").
3. **`describe_table`** on demand for column detail and categorical values (data values are Indonesian, e.g. drug classes, so the model must look them up instead of guessing).

4. **Glossary** in the system prompt: what business words mean in this warehouse (below).

No few-shot SQL examples in the first version. They are a later variant, and none may come from the held-out split.

### Glossary (`semantic/glossary.yml`)

A lightweight semantic layer, not a formal ontology. The star schema already says what the entities and relationships are; the glossary adds only what the schema cannot say: how a **metric** is calculated and which column or filter a **business term** stands for. Domain notes (layer 2) are about modelling traps; the glossary is about meaning. Where the two overlap (voided sales), the glossary carries the definition and the note carries the warning.

```yaml
version: 1
warehouse_commit: e323dbe        # same commit as schema/marts.json

metrics:
  - id: net_sales
    label: Net sales
    synonyms: [revenue, turnover, sales value]
    description: Value of items sold after discounts, voided sales excluded.
    table: fct_sales_line
    expression: sum(net_amount)
    filters: ["is_voided = false"]
    additivity: additive          # additive | semi_additive | non_additive
    unit: IDR

  - id: gross_margin_pct
    label: Gross margin %
    synonyms: [margin, margin rate]
    description: Gross margin as a share of net sales.
    table: fct_sales_line
    expression: sum(gross_margin_amount) / nullif(sum(net_amount), 0)
    filters: ["is_voided = false"]
    additivity: non_additive      # recompute from its parts at every level
    unit: ratio

  - id: stock_on_hand
    label: Stock on hand
    synonyms: [inventory, stock level]
    description: Units in stock at the end of a day.
    table: fct_stock_daily
    expression: sum(qty_on_hand)
    additivity: semi_additive
    not_additive_over: [date_key] # pick one date, never sum across dates
    unit: units

terms:
  - term: short-dated batch
    synonyms: [short-dated stock]
    description: A batch that arrived with little shelf life left.
    table: dim_batch
    filter: "is_short_dated = true"

  - term: non-member sale
    synonyms: [walk-in sale]
    description: A sale with no member attached.
    table: dim_sale_profile
    filter: "is_member = false"
```

Fields:

| Field | In | Meaning |
| --- | --- | --- |
| `id` / `term` | both | unique name; `id` is a stable identifier, `term` is the phrase itself |
| `synonyms` | both | other phrasings; a phrase may appear in only one entry, so no word has two meanings |
| `description` | both | one sentence, shown to the model |
| `table` | both | the `marts` table the entry is defined on |
| `expression` | metrics | a SQL aggregate over `table` |
| `filters` / `filter` | both | conditions that are part of the definition |
| `additivity` | metrics | `additive`, `semi_additive` (with `not_additive_over`) or `non_additive` |
| `unit` | metrics | `IDR`, `units`, `ratio`, `days` |

The entries above show the format; the real ones are written in phase 4 and checked against the schema card. Rules:

- The whole file is rendered into the system prompt (it stays small: a few dozen entries). Looking entries up by search is the next project, which reuses this file as a document source.
- Entries come from the warehouse docs and from failures on the `dev` split. Nothing is added because of a `test` question.
- An entry earns its place only if it changes an answer. A term the model already resolves from column names and descriptions is left out.

## 6. Guardrails

Enforced in `guard.py`; the prompt only explains them.

| Risk | Control |
| --- | --- |
| Writes or DDL | connection opened with `read_only=True`; the statement must parse as exactly one `SELECT` (CTEs allowed) |
| Reading outside the warehouse | `enable_external_access = false` and `lock_configuration = true` on the connection; no `ATTACH`, `COPY`, `INSTALL`, `LOAD`, `PRAGMA`, `SET` |
| Other schemas (`raw`, `staging`) | only `marts` and DuckDB's information schema may be referenced |
| Huge results | results cut to 200 rows; the model is told the true row count |
| Runaway queries | 10 s timeout, the query is interrupted |
| Runaway loops | at most 8 tool calls and a token budget per question; hitting either returns `cannot_answer` |
| Invented answers | `cannot_answer` is a first-class outcome and is scored (§7) |
| Instructions hidden in data | tool output is data; the warehouse is synthetic and built from a pinned commit, so the risk is noted, not engineered against |
| Secrets | the API key comes from the environment (`.env` is git-ignored); logs never include it |

### Implementation (phase 1)

`agent/guard.py`, checked against DuckDB 2.0.1:

- The statement is split with `duckdb.extract_statements` and its type must be `SELECT`. Its parse tree (`json_serialize_sql`) is then walked: every table reference must be in `marts` or the information schema, or be a marts table or a CTE when it has no schema; `SHOW`, `DESCRIBE` and `SUMMARIZE` are refused; table functions are refused except `range`, `generate_series` and `unnest`. Checking the tree instead of the text is what makes quoting, upper case, comments and subqueries irrelevant.
- The connection sets `enable_external_access = false`, `python_enable_replacements = false`, `TimeZone = 'Asia/Jakarta'` and then `lock_configuration = true`, all as global settings, and `schema = 'marts'` for the session. It then reads the settings back and refuses to be used if any is not as expected.
- **DuckDB keeps one database instance per file in a process**, and the lock belongs to the instance. A second connection to the same file (the evaluation runner opens one for the agent and one for scoring) inherits the lock-down instead of applying it. The first version tried to apply it again and failed; a test now opens two connections.
- **Time zone**: the pharmacy runs on Jakarta time, and casting a timestamp to a date depends on the session time zone, so it is pinned. Reading timestamps in Python needs the `tzdata` package on Windows.
- **The lock does not cover the search path**: a session can still run `set schema = 'raw'` afterwards. The statement check is therefore the control for other schemas, not the connection. A test pins this behaviour so a DuckDB upgrade that changes it is noticed.
- A `PIVOT` statement is not a `SELECT` to DuckDB and is refused; conditional aggregation does the same job.
- The timeout is a timer that calls `interrupt()` on the connection. The connection stays usable afterwards.
- When a result is cut to 200 rows, the true row count comes from a second `count(*)` over the same query, inside the same timeout.
- Errors are three classes the loop can tell apart: `GuardError` (refused before running), `QueryError` (DuckDB failed; the message keeps DuckDB's "did you mean" hint) and `QueryTimeout`. Every row of this table has at least one pytest case, including an adversarial list (multi-statement input, comments hiding DML, `read_csv`, `ATTACH`, a `marts`-looking name in another schema).

## 7. Evaluation

**Set.** `evals/questions.yml`, at least 50 questions against the one-year, seed-42 build:

| Category | About | Count (min) |
| --- | --- | --- |
| `single` | one fact, simple filter or aggregate | 8 |
| `join` | fact + 1–3 dimensions | 10 |
| `scd2` | historical vs. current attribute (price rises, reclassified products, member tier changes) | 8 |
| `snapshot` | stock on a date, stock trend, near-expiry | 6 |
| `accumulating` | supplier lead time, late and short deliveries, open POs | 6 |
| `time` | relative dates on the simulated clock, month and weekday logic | 5 |
| `unanswerable` | data the warehouse does not have (competitor prices, doctor names, 2024) | 4 |
| `ambiguous` | needs a stated assumption ("best branch") | 3 |

Each entry: `id`, `question`, `category`, `gold_sql`, `compare` (`set`, `ordered`, `scalar` or `first`), `split` (`dev` or `test`), optional `tags` and optional `notes`. At least 12 questions, spread over both splits, carry the tag `business_term`: they use a business word ("margin", "walk-in sales") and name no column, so the glossary variant has something to prove. Simplified slices of the ten analyses in the warehouse repo are one source of questions; their findings are not given to the agent.

**Split.** 60% `dev`, used freely while tuning prompts; 40% `test`, run only for reported numbers. Prompts and domain notes must not quote `test` questions.

**Scoring.** Execution accuracy: run the agent's final SQL and the gold SQL on the same file and compare results.

- column names and column order are ignored; row order matters only for `ordered`
- a date equals its yyyymmdd key (2025-12-25 and 20251225): the warehouse has both for every date, and either answers a question that asks for the date
- numbers match within a relative tolerance of 1e-9; decimals and floats compare by value. Both results come from the same file, so only floating-point noise needs forgiving (the first draft said 1e-6, which would have accepted a yearly total missing one small sale)
- extra columns in the agent's result are allowed when the gold columns are all present (`set` and `ordered`)
- `scalar`: the gold result is one value and the agent's result must be one row containing it. `first`, for "which one is highest" questions: the agent's first row must contain the value, so a full ranking with the winner on top also counts
- `unanswerable`: correct only if `cannot_answer` is set
- `ambiguous`: scored against each accepted gold SQL; correct if any matches and an assumption is stated

A question is either correct or not. There is no LLM judge in the first version; a wrong-but-plausible answer is the failure this project is about.

**Metrics per run.** Accuracy overall, per category, per split and on the `business_term` subset; mean tool calls; share of questions with at least one SQL error and the share that recovered; input, output and cached tokens; cost per question; p50 and p95 latency.

**Reports.** `evals/results/<time>-<variant>-<split>.md` and `.json`, committed. The README shows the latest comparison table.

### Implementation (phase 3)

- **The set** (`evals/questions.yml`): 50 questions, 31 `dev` and 19 `test`, every category in both splits, 13 tagged `business_term`. `evals/questions.py` loads and validates it.
- **Gold SQL is verified three ways**: each query passes the guard against the schema card (in CI, no database); each runs on the real warehouse and returns rows (locally, skipped in CI); and `python -m evals.run --dry-run` repeats that check from the command line.
- **The traps are real in this data**: net sales are Rp 7,919,080,365 without voided lines and Rp 7,958,332,215 with them; "Vitamin & Suplemen" sales are Rp 2.56 billion by the category at the time of sale and Rp 2.08 billion by today's category; 5,238 members bought something, while counting member keys gives 6,407.
- **The scorer** (`evals/score.py`) matches the agent's columns to the gold columns by their values. It was checked on the real warehouse with two scripted "models": one answering with the gold SQL scores 50/50, and one answering ten questions with the plausible wrong query for each trap scores 0/10.
- **The runner** (`evals/run.py`): `python -m evals.run --variant B [--split dev|test|all] [--ids ...] [--limit N] [--max-tokens N] [--max-cost X]`. It runs the dev split unless told otherwise, stops when a cap is reached, writes one trace per question to `runs/eval-<time>-<variant>/` and the report to `evals/results/<time>-<variant>-<split>.md` and `.json`.
- **Variants A–D** are files in `evals/variants/`. The model comes from `LLM_MODEL` (variant C: `LLM_MODEL_SMALL`) and prices from `LLM_PRICE_*` (variant C: `LLM_SMALL_PRICE_*`), unless a variant file states them.
- **A limit of the held-out split**: the `test` questions were written by the same author as the domain notes, right after them. The notes do not quote them (a test checks that), and they have not been changed since; but the split protects against tuning from now on, not against what the author already knew.

### First run against a real model (phase 4, in progress)

Variant B on the `dev` split, model `deepseek-v4.1-flash-1017` through an OpenAI-compatible endpoint, 2026-12-21. Report: [`evals/results/20261221T055103Z-B-dev.md`](../../evals/results/20261221T055103Z-B-dev.md).

| Measure | Value |
| --- | --- |
| Accuracy | 28/31 (90%) |
| Business-term questions | 7/9 (78%) |
| Mean tool calls per question | 3.8 |
| Questions with a SQL error | 0 of 31 |
| Tokens per question | about 14,300, of which 86% of the input was read from the provider's cache |
| Latency p50 / p95 | 9.6 s / 21.4 s |
| Cost | not recorded: no prices were configured |

All thirteen `scd2`, `snapshot`, `unanswerable` and `ambiguous` dev questions were answered correctly, including the ones built on the traps in §2. The three failures are not modelling errors:

- `accumulating-02` and `accumulating-03`: the right query, but with `ROUND(..., 2)` and `ROUND(..., 4)` in the final SQL, so the result differs from the unrounded gold values. A presentation choice the contract does not yet forbid.
- `time-01` ("last month"): the model read it as the last month with data, December 2025, and said so in its assumptions. The gold reading is November: the last day with data is "today". The domain note states that rule without spelling out this case.

One change was made before this run, from a three-question smoke test: the model answered "how many sales lines were voided" with the right number but handed in a two-row breakdown as its final SQL. The `answer` tool and the prompt now say the final SQL must return only what was asked.

Limits of this number: one run, one model, the dev split only, and the prompt was adjusted once against a dev question. The held-out split has not been run. The held-out `time` questions do not include a relative date ("last month"), so that reading is only measured on dev.

### Second run, and what it showed about the evaluation itself

Two rules were added after the first run: no rounding in the final SQL, and "today" is the last day with data even when that day ends a month. Variant B was then run again on the `dev` split, same model. Report: [`evals/results/20261221T060447Z-B-dev.md`](../../evals/results/20261221T060447Z-B-dev.md).

The score was 28/31 again, with different failures:

| Question | First run | Second run | What happened in the second run |
| --- | --- | --- | --- |
| `accumulating-02`, `accumulating-03` | wrong (rounded) | right | the rounding rule worked |
| `time-01` ("last month") | wrong (December) | wrong | the model's stated assumption was now right ("last month is November 2025") but its SQL still filtered on month 12: reasoning and query disagreed |
| `time-02` (last 7 days) | right | wrong | right figures, but the dates came back as `date_key` (20251225) instead of `date_day`: a false negative of the scorer |
| `scd2-05` (gold-tier members) | right (263) | wrong (259) | the model left out deleted accounts this time. The question did not say, and both readings are defensible: a flaw in the question |

What was changed, and what was not:

- **Scorer**: a date now equals its yyyymmdd key. Rescored with that rule, the second run is 29/31; the first run is unchanged at 28/31.
- **Question `scd2-05`** was reworded to say that deleted accounts do not count (gold: 259). Its earlier results are not rescored, since the question changed.
- **`time-01`** is left as a real failure of the model.

Two lessons for the numbers that will be reported:

- **Run-to-run variation is at least two questions in 31** with this model at the provider's default temperature. A single run cannot separate variants that differ by less than that. Reported numbers need repeated runs (at least three per variant) and, if the provider allows it, `LLM_TEMPERATURE=0`.
- **The first runs tested the evaluation as much as the agent**: of five distinct failures so far, two were modelling-free presentation choices fixed by a prompt rule, one was a scorer false negative, one an underspecified question, and one a real model error.

### Variants A and B, three runs each (dev split)

Model `deepseek-v4.1-flash-1017`, temperature 0, 2026-12-21, after the prompt, scorer and question changes above. Reports: `evals/results/20261221T08*-A-dev.md` and `-B-dev.md`.

| Variant | Run 1 | Run 2 | Run 3 | Failures | Mean tool calls | Tokens per question |
| --- | --- | --- | --- | --- | --- | --- |
| A: schema card only | 30/31 | 30/31 | 29/31 | `time-01` in all three; `scd2-04` once | 4.3 | about 14,800 |
| B: A plus domain notes | 31/31 | 31/31 | 31/31 | none | 3.6 | about 14,400 |

What this does and does not show:

- **Temperature 0 narrows the variation but does not remove it**: A lost a second question in one run of three.
- **The domain notes are worth one question here**, `time-01` ("last month"): the rule that "today" is the last day with data exists only in the notes. They also save about 0.7 tool calls per question.
- **Variant A is not a naive baseline.** It reads the warehouse's own dbt descriptions through `describe_table` (49 of 164 tool calls in one run), and those already say "filter `not is_voided` for sales figures" and "product version in effect at the time of the event". Most of the modelling knowledge reaches the model from the warehouse documentation, not from the notes. Variant D (no `describe_table`) is the comparison that will show what that documentation is worth.
- **The dev split is saturated and was tuned on.** B's 31/31 comes after two prompt changes, one scorer fix and one reworded question, all prompted by dev failures. It is not an estimate of accuracy on new questions; the held-out split is, and it has not been run.
- With 31 questions, a difference of one question between variants is within what one more run could change.

Cost was not recorded (no prices configured). The six runs used about 2.6 million input tokens, 86% of them read from the provider's cache, and 0.15 million output tokens.

### Variant D, three runs (dev split)

Same model and temperature, 2026-12-21. Reports: `evals/results/20261221T08*-D-dev.md`.

| Variant | Run 1 | Run 2 | Run 3 | Failures | Mean tool calls | Tokens per question | Latency p50 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| D: B without `describe_table`, full schema in the prompt | 31/31 | 30/31 | 31/31 | `unanswerable-01` once | 3.0 | about 14,900 | 8.7 to 9.7 s |

- **`describe_table` does not pay for itself on this split.** D matches B's accuracy within one question, with 0.6 fewer tool calls and about the same tokens and latency: the larger prompt is read from the cache, so it costs little. With a warehouse of 12 tables the whole schema fits in the prompt; the tool would matter for a schema that does not.
- **The one failure is the more serious kind**: asked what competing pharmacies charge, the agent answered with the pharmacy's own prices instead of saying the warehouse has no competitor data. It refused correctly in the other two runs.
- **Correction to the note above**: D does not remove the warehouse documentation. It moves the same dbt descriptions from the tool into the prompt. No variant measures the agent without that documentation, so "what the documentation is worth" is still unmeasured. A variant with names and types only would measure it.
- **The dev split no longer separates the variants with this model**: A, B and D all score 29 to 31 of 31. The remaining ways to learn something are the held-out split, a smaller model (variant C) and harder questions.

### Held-out split: variants A, B and D, three runs each

Model `deepseek-v4.1-flash-1017`, temperature 0, 2026-12-21. The prompt, scorer and questions were frozen at commit `f9c0482` before these runs. Reports: `evals/results/20261221T09*-test.md` and `20261221T085*-test.md`.

| Variant | Run 1 | Run 2 | Run 3 | Business-term questions | Mean tool calls | Tokens per question | Latency p50 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A: schema card only | 19/19 | 19/19 | 19/19 | 4/4 | 4.2 | about 14,500 | 10.8 to 12.0 s |
| B: A plus domain notes | 19/19 | 19/19 | 19/19 | 4/4 | 3.3 | about 14,900 | 8.9 to 10.2 s |
| D: B without `describe_table` | 19/19 | 19/19 | 19/19 | 4/4 | 2.8 | about 14,000 | 9.4 to 9.9 s |

How to read this:

- **The agent answers every held-out question, in every run, in every variant.** These questions were never used to change the prompt, the scorer or the questions.
- **The evaluation has hit its ceiling and cannot rank the variants on accuracy.** 19 of 19 on 19 questions says the true accuracy on questions like these is high, not that it is 100%: with no failures in 19, a 95% interval still reaches down to about 85%. The variants differ only in cost: D needs a third fewer tool calls than A.
- **The grading was checked for leniency after seeing the result**: each answer was scored against the gold result of every other held-out question and none was accepted, no answer was an empty result, and both unanswerable questions were refused. Together with the trap check in phase 3 (ten plausible wrong queries, all marked wrong), a lenient scorer is unlikely to be the reason.
- **The held-out questions are easier than the dev ones in one known way**: none uses a relative date ("last month"), the one question variant A fails on dev.
- **Same author, same style**: the questions were written by the person who wrote the domain notes, they name things much as the schema does, and the warehouse is small (12 tables) and well documented. Real users phrase things worse.

What would make the evaluation informative again: harder questions written without looking at the schema (multi-step, vaguer wording, more relative dates), a smaller model (variant C), and a variant with column names and types only. The held-out split is now used: new hard questions need a new held-out set.

### The hard set (`evals/questions_hard.yml`)

Written on 2026-12-21, after the held-out result above, to give the evaluation room below its ceiling. 28 questions, 14 `dev` and 14 `test`, in the same format; run with `--set hard`. Reports are named `<time>-<variant>-hard-<split>`.

| Category | Questions | What makes them harder |
| --- | --- | --- |
| `time` | 6 | relative periods ("this month against last month", "this quarter", "the last three complete weeks"), averages per day |
| `join` | 8 | ratios and shares, the top item inside each group, transactions against lines |
| `scd2` | 5 | changes between versions (price changes, tier upgrades), a cohort, repeat customers |
| `snapshot` | 3 | an average over days of a daily total, month-end values, expiry |
| `accumulating` | 3 | open orders, actual against typical lead time |
| `unanswerable` | 2 | the data looks close to enough (gross margin but no operating costs; prescription numbers but no prescriber) |
| `ambiguous` | 1 | "which month was our best": December by sales, May by transactions |

How it was checked, without a model:

- every gold query passes the guard and returns rows on the real warehouse (`--dry-run --set hard`, and in the tests);
- 30 plausible wrong queries were scored against the gold results (lines instead of transactions, a fraction instead of a percentage, the average row instead of the average day, version counts instead of changes, today's category, the wrong month, voided lines kept). 29 were rejected. The one accepted, counting member keys in `hard-scd2-04`, gives the same number as the right query in this data; the question stays, with a note that it does not catch that mistake.

Known weaknesses: the questions are again by the same author, who had seen the schema and every earlier result; they are harder in structure, not in vocabulary, and still in English. Where a row could be labelled several ways (a week, a month), the gold query returns the figures only, which accepts an answer with wrong labels and right figures.

**Not yet run** on its held-out split.

### Hard set, dev split: variants A, B and D, three runs each

Model `deepseek-v4.1-flash-1017`, temperature 0, 2026-12-21. Nothing was changed between writing the set and these runs. Reports: `evals/results/*-hard-dev.md`.

| Variant | Run 1 | Run 2 | Run 3 | Failures | Mean tool calls | Tokens per question | Latency p50 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A: schema card only | 13/14 | 13/14 | 12/14 | `hard-snapshot-01` in all three; `hard-accumulating-01` once | 5.5 | about 19,900 | 13.1 to 15.6 s |
| B: A plus domain notes | 14/14 | 13/14 | 14/14 | `hard-join-08` once | 4.8 | about 18,800 | 12.5 to 13.0 s |
| D: B without `describe_table` | 14/14 | 14/14 | 14/14 | none | 3.6 | about 17,700 | 10.1 to 11.4 s |

- **The harder questions cost more and are still answered**: about a third more tool calls and tokens than the first set, and 39 of 42 answers right with the domain notes (B and D together).
- **The one stable difference between variants is the same as before**: without the domain notes, "last month" is read as December (`hard-snapshot-01`, three runs of three). On relative dates the notes are worth something; nowhere else is a difference visible.
- **The two other failures are about the shape of the answer, not the figure**: a full ranking handed in where one number was asked (`hard-accumulating-01`), and a write-off returned as a negative number where the question asked for a positive one (`hard-join-08`). Each happened once in three runs.
- **This set does not separate the variants on accuracy either.** With this model, a 12-table warehouse and its dbt descriptions, questions of this kind are close to solved. That is a finding about the task, not only about the agent: the documentation the warehouse already had does most of the work.
- No prompt change was made from these failures.

What could still be learned: a smaller model (variant C), a variant without the dbt descriptions (done below), and questions written by someone who has not seen the schema.

### Variants F and G: the warehouse without its documentation

Added 2026-12-21. `documentation: false` strips the schema card to table names, column names and types (`agent.schema.strip_documentation`): no table kind or grain, no descriptions, no foreign-key targets, no accepted values. `describe_table` still lists the distinct values of short text columns, which is data. F has no domain notes; G has them. Same model, temperature 0, dev splits, three runs each. Reports: `evals/results/*-F-*` and `*-G-*`.

| Variant | Documentation | Domain notes | Main set, dev (of 31) | Hard set, dev (of 14) | Mean tool calls, main / hard |
| --- | --- | --- | --- | --- | --- |
| F | no | no | 28, 29, 28 | 12, 13, 11 | 4.9 / 6.1 |
| A | yes | no | 30, 30, 29 | 13, 13, 12 | 4.3 / 5.5 |
| G | no | yes | 31, 30, 31 | 14, 14, 14 | 3.9 / 5.0 |
| B | yes | yes | 31, 31, 31 | 14, 13, 14 | 3.6 / 4.8 |

- **Without documentation or notes the agent loses one to two more questions per run**, and they are the slowly-changing-dimension ones (`scd2-03` and `scd2-04` in all three runs, `hard-scd2-04` in two).
- **It does not get them wrong: it runs out of steps.** The traces show the model working out the structure from the data (221 product rows for 134 products, version windows that contain every sale, voided lines) and reaching the limit of 8 tool calls just before the final query. It then says it has no verified figure instead of guessing. So what the documentation buys is exploration the agent does not have to do: 0.6 fewer tool calls per question on average, and the difference between finishing and not finishing on the hardest ones.
- **The domain notes replace the documentation completely here**: G equals B. Seven short rules written by hand are worth as much to this model as the dbt descriptions. The reverse does not hold: documentation without notes (A) still reads "last month" as the wrong month.
- The F failures on "last month" (`time-01`, `hard-snapshot-01`) are the same as A's: that rule exists only in the notes.

Limits: one model; three runs per cell; differences of one question are within run-to-run variation, and only the scd2 failures and the "last month" failures repeat in every run. A higher step limit would probably let F finish the scd2 questions at a higher cost; that was not tried.

### Hard set, held-out split: variants A, B, D, F and G, three runs each

Model `deepseek-v4.1-flash-1017`, temperature 0, 2026-12-21. Prompt, scorer and questions were frozen at commit `8446121`. Reports: `evals/results/*-hard-test.md`.

One question was scored wrongly, and that is reported first. `hard-accumulating-03` asks which supplier short-ships most often; the gold query returned the supplier code, and in 13 of 15 runs the agent named the right supplier by name and was marked wrong. The committed reports are left as scored. The table gives both counts; the corrected one changes that single question and nothing else, and was computed from the recorded SQL without calling the model. The question now accepts the code or the name.

| Variant | Documentation | Notes | As scored (of 14) | Corrected (of 14) | Mean tool calls | Tokens per question |
| --- | --- | --- | --- | --- | --- | --- |
| F | no | no | 9, 10, 11 | 10, 11, 12 | 6.9 | about 19,800 |
| A | yes | no | 12, 11, 12 | 13, 12, 13 | 5.7 | about 18,900 |
| G | no | yes | 12, 13, 12 | 13, 14, 13 | 5.4 | about 17,800 |
| B | yes | yes | 13, 13, 12 | 14, 14, 13 | 5.0 | about 19,000 |
| D | yes, in the prompt | yes | 14, 14, 13 | 14, 14, 14 | 4.1 | about 20,300 |

Corrected totals over three runs: F 33 of 42 (79%), A 38 (90%), G 40 (95%), B 41 (98%), D 42 (100%).

What the held-out split shows:

- **The order of the variants is the one the dev split suggested, and here it is visible**: no documentation and no notes is clearly worst; either one recovers most of the loss; both together are best. This is the first split on which the variants separate by more than one question.
- **Without documentation and notes (F) the errors are now real ones, not only running out of steps**: repeat customers counted by member key (5,681 instead of 4,627) or with the "not a member" row included (4,628), and twice a run that reached the step limit.
- **"Last month" is still the weak point.** `hard-time-04` fails in every run of A and F, which have no notes, and in two of three runs of G, which has them: the model read "last month" as December although the note says otherwise. B and D got it right every time. The note helps; it is not reliable.
- **Putting the full schema in the prompt (D) is the best variant on both hard splits** and uses the fewest tool calls. It was never worse than B.
- **One wrong answer with everything available** (B, once): a query for members who moved up a tier that returned 0, handed in without a sanity check.

Limits: 14 questions, three runs, one model. The differences between A, G, B and D are one to four answers out of 42 and should be read as an ordering, not as measured effect sizes. The gap between F and the rest (5 to 9 answers) is the only one large enough to rely on. Both held-out splits are now used.

## 8. Variants to compare

| Variant | Purpose |
| --- | --- |
| A. Schema card only | baseline |
| B. A + domain notes | what the modelling knowledge is worth |
| C. B with a smaller, cheaper model | accuracy per unit of cost |
| D. B without `describe_table` | whether the extra tool pays for its tokens |
| E. B + glossary | what explicit business meaning adds on top of modelling notes, overall and on the `business_term` subset |

E is compared with B on accuracy and on cost: the glossary adds input tokens to every question, so the report states the extra cost per question next to the gain. If E does not beat B, that is reported as the finding, with the questions where it helped and where it did not.

Each variant is one config file under `evals/variants/`, naming the model and its prices (input, cached input, output); the code holds no price list. A full run of all variants has a hard budget cap; the runner stops when it is reached.

## 9. Testing

Runs without network or API key, in CI on every push and pull request:

- `guard.py`: every control in §6, plus the adversarial list
- `score.py`: each comparison mode, tolerance, extra columns, empty results
- `schema.py`: the committed schema card loads and covers every table referenced by the gold SQL
- `glossary.yml`: valid against its format; ids and phrases unique across entries; every `table` and every column named in an expression or filter exists in the schema card; when a warehouse file is present, each metric runs as `select <expression> from marts.<table> where <filters>` through the guard
- `loop.py`: driven by a scripted fake client (tool call → error → corrected call → answer; step cap; budget cap)
- gold SQL: when a warehouse file is present, every `gold_sql` runs, passes the guard and returns rows (skipped otherwise)

The evaluation itself costs money and needs a secret, so it runs by hand (`python -m evals.run`), not in CI.

## 10. Phases

| Phase | Scope |
| --- | --- |
| 0 | Repo and documentation foundation (this spec, ADR 0001) |
| 1 | `guard.py` + read-only connection + tests; schema card script |
| 2 | Tools, agent loop, CLI; fake-client tests |
| 3 | Evaluation set (dev split first), scorer, runner |
| 4 | Baseline run, variants A–D, glossary and variant E, held-out numbers, report |
| 5 | README with results and failure analysis; static results page; portfolio card |

### Static results page (phase 5)

A page that shows the agent at work without running it: no API key on a server, no cost per visitor, nothing to abuse. A live demo stays out of scope (§13).

What the page shows:

- the comparison table of variants A–E: accuracy overall, per category and on the `business_term` subset, cost per question, latency
- a handful of **recorded runs**, chosen by hand: successes and failures, at least one per trap in §2. Each shows the question, every step (tool, input, a shortened result), the final SQL, the answer with its assumptions, and the usage figures
- the guardrails, with two or three refused statements and the message the model got back

How it is fed, the same way pharmacy-warehouse feeds warehouse.vvizh.com:

- every agent run writes a trace (`runs/*.jsonl`, git-ignored): one line per turn with the tool calls, their inputs, results or errors, tokens and timing. The format (version 1) is documented in `agent/trace.py`
- `scripts/export_site.py` turns the latest evaluation reports and the chosen traces into `export/agent.json` (a versioned contract, like the warehouse's `case.json`). The file is generated and committed; it is not edited by hand
- recorded runs are replayed from the file. The page makes no LLM call and runs no SQL

Everything in the export is synthetic warehouse data, so result rows can be published. No recorded run uses a question from the `test` split, so publishing the page does not leak the held-out set: recorded runs come from the `dev` split or are written for the page.

Tests: the export validates against its contract; every recorded run in it refers to a trace that exists and to a question outside the `test` split.

### Implementation (phase 5, export)

- `scripts/export_site.py` builds `export/agent.json` (contract `schema_version` 1.0, the key the warehouse site's case contract uses) from the committed reports, `evals/results/corrections.json`, the guard and nine recorded runs. It makes no model call and opens no database, so it can be rebuilt anywhere; a test fails when the committed file is not what the script builds.
- Only reports run at temperature 0 on a whole split are counted. The two first runs of variant B (provider's default temperature, before the scorer fix) stay in `evals/results/` and are left out.
- Each result cell is one (set, split, variant) over its runs: correct answers per run as scored and after corrections, accuracy, per-category counts, the ids of failed questions, mean tool calls and tokens, median p50 latency.
- Recorded runs are picked by hand in `export/recorded_runs.yml`: six successes (one of them a recovery from a SQL error), two wrong answers and one run that ran out of steps. Their traces are copied to `export/traces/` because `runs/` is not committed. The script refuses a held-out question, and a test checks that no held-out question text is in the export; failed held-out questions appear by id only.
- Difference from the plan above: the comparison covers variants F, A, G, B and D, not A to E. Variants C (smaller model) and E (glossary) were not run. Cost per question is absent because no prices were configured.

The page is live at [warehouse.vvizh.com/pharmacy/agent/](https://warehouse.vvizh.com/pharmacy/agent/), built by the warehouse site ([ADR 0004](../adr/0004-results-page-on-the-warehouse-site.md)). A live demo is a separate, proposed piece of work: [live-demo.md](live-demo.md).

## 11. Done criteria

- [ ] `python -m agent "…"` answers a question with text, SQL and usage figures
- [ ] No test in the adversarial list gets past the guard
- [ ] ≥ 50 evaluation questions, every gold SQL verified against the seed-42 build
- [ ] Held-out accuracy, cost per question and latency are reported for variants A–E
- [ ] The README names at least three real failure cases and what fixed (or did not fix) them
- [ ] The static results page shows the variant comparison and at least six recorded runs, including failures
- [ ] CI is green without any API key

A target of 80% held-out accuracy for variant B is a hope, not a criterion: the result is reported whatever it is.

## 12. Open decisions

Each becomes an ADR when it is settled.

| Decision | Recommendation | Why |
| --- | --- | --- |
| Which provider and models to run the evaluation on | settled in practice: one model through an OpenAI-compatible endpoint (§7); a second, smaller model is still open | the code is provider-neutral ([ADR 0003](../adr/0003-provider-neutral-llm-interface.md)); only the evaluation needs a choice, and a budget |
| ~~Where the results page lives~~ | settled: `/pharmacy/agent/` on warehouse.vvizh.com ([ADR 0004](../adr/0004-results-page-on-the-warehouse-site.md)) | the page is specified in the vvizh-warehouse repo |
| How CI gets a warehouse file | not needed in the first version (gold-SQL tests skip without it) | building it needs Postgres and the simulator; a published DuckDB artifact from the warehouse repo is the later answer |

## 13. Out of scope (for now)

- A live web or chat interface where visitors ask their own questions: it needs a backend holding the API key, rate limits and a spending cap. The static results page (§10) covers the portfolio need; the loop would not change if a live demo were added later
- Retrieval over the warehouse docs and an MCP server (the next project; this agent's tools are shaped so they can be exposed that way)
- Few-shot example selection, fine-tuning, an LLM judge
- Multi-turn conversations: one question, one answer
