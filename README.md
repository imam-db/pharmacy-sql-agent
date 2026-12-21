# pharmacy-sql-agent

A text-to-SQL agent over the star schema of [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse): ask a business question in plain language, get the answer, the SQL behind it, and what it cost.

**Status: evaluated; results below.** The agent, its guardrails and the evaluation are done. A static results page and a smaller-model variant are still open ([roadmap](docs/roadmap.md)).

What it shows:

- a hand-written agent loop with tool calling: no framework, no vendor SDK
- guardrails in code: read-only connection, one `SELECT`, marts only, row cap, timeout, step cap
- an evaluation with gold SQL, held-out questions and repeated runs
- a measured answer to one question: what is the documentation of a warehouse worth to an agent?

## Results

78 questions with gold SQL, in two sets: a first set of 50 and a harder set of 28 written when the first one turned out too easy. Each set has a development split, used to tune the prompt, and a held-out split, run once at the end. One model (`deepseek-v4.1-flash-1017`, temperature 0), three runs per cell.

Five variants of what the agent is given:

| Variant | Warehouse documentation (dbt) | Hand-written domain notes | Schema |
| --- | --- | --- | --- |
| F | no: names and types only | no | summary in the prompt, details by tool |
| A | yes | no | summary in the prompt, details by tool |
| G | no | yes | summary in the prompt, details by tool |
| B | yes | yes | summary in the prompt, details by tool |
| D | yes | yes | everything in the prompt, no `describe_table` tool |

Held-out accuracy, as correct answers over three runs:

| Variant | First set (19 questions) | Hard set (14 questions) | Tool calls per hard question |
| --- | --- | --- | --- |
| F | not run | 33 of 42 (79%) | 6.9 |
| A | 57 of 57 | 38 of 42 (90%) | 5.7 |
| G | not run | 40 of 42 (95%) | 5.4 |
| B | 57 of 57 | 41 of 42 (98%) | 5.0 |
| D | 57 of 57 | 42 of 42 (100%) | 4.1 |

What this says:

- **The first set could not tell the variants apart**: 19 of 19 everywhere. That is a result about the questions, and the reason the hard set exists.
- **Documentation matters most when there is nothing else.** With names and types only, the model still works out that the product dimension is versioned, from the data, but it spends its 8 tool calls doing so and often has none left for the answer. When it does answer, it makes the classic mistakes: repeat customers counted by version key (5,681 instead of 4,627).
- **A page of hand-written rules is worth about as much as the documentation** (G against A), and the two together are best.
- **Putting the whole schema in the prompt beat fetching it by tool**, with fewer tool calls and about the same tokens, because the provider caches the prompt. On a 12-table warehouse the tool does not pay for itself.

## Where it fails

Read from the traces, not guessed:

- **"Last month."** The data ends on 2025-12-31, so last month is November. Without the domain notes the model answers for December in every run. With the note that says otherwise it still got it wrong in two of three runs of one variant. A rule in the prompt helps; it is not a guarantee.
- **Answering what cannot be answered.** Asked for competitors' prices, one run in three answered with the pharmacy's own prices: fluent, with SQL that runs, and wrong. It refused correctly in the other runs.
- **No sanity check.** One query for members who moved up a tier returned 0 and was handed in.
- **The shape of the answer.** A full ranking where one number was asked, a rounded figure, a negative number where a positive one was asked. These are right in substance and wrong for a program that reads the result; two rules in the prompt removed most of them.

## Limits of these numbers

- One model, one provider, three runs per cell. Differences of one or two answers between variants are within run-to-run variation: only the gap between F and the rest is large enough to rely on.
- The questions were written by the author of the domain notes, who knew the schema. Real users phrase things worse.
- The evaluation itself needed fixing along the way, and the fixes are recorded: the scorer rejected a date given as its `yyyymmdd` key, one question was ambiguous, and one held-out question accepted a supplier's code but not its name. The last one changed 13 answers; the table above uses the corrected counts and the [spec](docs/specs/text-to-sql-agent.md#7-evaluation) gives both.
- Both held-out splits are now used. Further tuning needs new held-out questions.
- Cost was not recorded. A question takes about 14,000 to 20,000 tokens, most of them read from the provider's cache, and 10 to 18 seconds.

Every run is in [`evals/results/`](evals/results/); the figures above are built from them by `scripts/export_site.py` into [`export/agent.json`](export/agent.json), together with nine recorded runs.

## Run it

```bash
uv sync
cp .env.example .env    # then set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
uv run --env-file .env python -m agent "Which branch sold the most in March 2025?" --steps
uv run --env-file .env python -m evals.run --variant B      # evaluation, dev split; costs money
uv run --env-file .env python -m evals.run --variant B --set hard   # the harder question set
uv run python -m evals.run --dry-run --split all            # check the gold SQL, no model call
uv run python scripts/export_site.py                        # rebuild export/agent.json from the reports
uv run pytest          # no key or warehouse file needed
```

Any provider with an OpenAI-compatible Chat Completions endpoint works ([ADR 0003](docs/adr/0003-provider-neutral-llm-interface.md)). The warehouse file is built in [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse) and found at `../pharmacy-warehouse/data/pharmacy.duckdb` or `PHARMACY_DUCKDB_PATH`.

Docs: [document map](docs/README.md) · [decisions](docs/adr/README.md) · [changelog](CHANGELOG.md)
