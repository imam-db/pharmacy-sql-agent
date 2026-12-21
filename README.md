# pharmacy-sql-agent

A text-to-SQL agent over the star schema of [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse): ask a business question in plain language, get the answer, the SQL behind it, and what it cost.

**Status: phase 1 of 5.** The SQL guard and the schema card exist and are tested; the agent itself is not written yet. The plan is in the [spec](docs/specs/text-to-sql-agent.md) and the [roadmap](docs/roadmap.md).

What it is meant to show:

- a hand-written agent loop with tool calling
- guardrails in code: read-only, one `SELECT`, row cap, timeout, step cap
- an evaluation set with gold SQL and a held-out split
- measured accuracy, cost and latency, compared across variants

Docs: [document map](docs/README.md) · [decisions](docs/adr/README.md) · [changelog](CHANGELOG.md)
