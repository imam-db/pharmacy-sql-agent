# pharmacy-sql-agent

A text-to-SQL agent over the star schema of [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse): ask a business question in plain language, get the answer, the SQL behind it, and what it cost.

**Status: phase 4 of 5, in progress.** The agent runs end to end (guarded SQL, tools, loop, CLI, traces) and has an evaluation of 50 questions with verified gold SQL. Results so far, on the 31 development questions with one model, three runs each: the schema card alone (variant A) gets 29 to 30 right, adding the domain notes (variant B) gets all 31, and putting the full schema in the prompt instead of a `describe_table` tool (variant D) gets 30 to 31 with fewer tool calls ([reports](evals/results/)). On the 19 held-out questions, which the prompt was never tuned on, all three variants get 19 of 19 in every run. That is a ceiling, not a ranking: the question set is too easy for this model to tell the variants apart, so a second, harder set of 28 questions was written (`--set hard`). On its 14 development questions the variants score 12 to 14: the only stable difference is that, without the domain notes, "last month" is read as the wrong month. With the warehouse's dbt documentation removed as well (variant F), the agent still works out the slowly changing dimensions from the data, but runs out of steps before it can answer; seven hand-written rules (variant G) make up for most of the missing documentation.

On the 14 held-out hard questions, three runs each (42 answers): no documentation and no notes 79%, documentation only 90%, notes only 95%, both 98%, both with the full schema in the prompt 100%. One question was mis-scored at first (it accepted a supplier's code but not its name); the figures are the corrected ones and the [spec](docs/specs/text-to-sql-agent.md#7-evaluation) gives both. The other variants and the held-out split have not been run. The plan is in the [spec](docs/specs/text-to-sql-agent.md) and the [roadmap](docs/roadmap.md).

What it is meant to show:

- a hand-written agent loop with tool calling
- guardrails in code: read-only, one `SELECT`, row cap, timeout, step cap
- an evaluation set with gold SQL and a held-out split
- measured accuracy, cost and latency, compared across variants

## Run it

```bash
uv sync
cp .env.example .env    # then set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
uv run --env-file .env python -m agent "Which branch sold the most in March 2025?" --steps
uv run --env-file .env python -m evals.run --variant B      # evaluation, dev split; costs money
uv run --env-file .env python -m evals.run --variant B --set hard   # the harder question set
uv run python -m evals.run --dry-run --split all            # check the gold SQL, no model call
uv run pytest          # no key or warehouse file needed
```

Any provider with an OpenAI-compatible Chat Completions endpoint works ([ADR 0003](docs/adr/0003-provider-neutral-llm-interface.md)). The warehouse file is built in [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse) and found at `../pharmacy-warehouse/data/pharmacy.duckdb` or `PHARMACY_DUCKDB_PATH`.

Docs: [document map](docs/README.md) · [decisions](docs/adr/README.md) · [changelog](CHANGELOG.md)
