# Roadmap

Technical detail: [specs/text-to-sql-agent.md](specs/text-to-sql-agent.md).

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Repo and documentation foundation: spec, first ADRs, roadmap | Done (spec is a draft, not yet reviewed) |
| 1 | SQL guard, read-only connection, schema card script, tests | Done (tests pass locally; CI not yet run, the repo has no remote) |
| 2 | Tools, agent loop, CLI, fake-client tests | Done |
| 3 | Evaluation set, scorer, runner | Done: 50 questions with verified gold SQL |
| 4 | Baseline run, variants A–D, glossary and variant E, held-out numbers, report | In progress: variant B on the dev split, two runs, 28/31 and 29/31 with one model; run-to-run variation is at least two questions, so reported numbers need repeated runs. Variants A, C, D, E and the held-out split not run |
| 5 | README with results and failure analysis; static results page (recorded runs, no live calls); portfolio card on vvizh | Not started |

## Future work (not scheduled)

- Retrieval over the warehouse docs and an MCP server exposing the same tools
- A published DuckDB artefact from pharmacy-warehouse, so CI here can run the gold SQL
- Few-shot example selection as an evaluation variant
