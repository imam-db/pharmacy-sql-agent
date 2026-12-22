# Roadmap

Technical detail: [specs/text-to-sql-agent.md](specs/text-to-sql-agent.md).

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Repo and documentation foundation: spec, first ADRs, roadmap | Done (spec is a draft, not yet reviewed) |
| 1 | SQL guard, read-only connection, schema card script, tests | Done |
| 2 | Tools, agent loop, CLI, fake-client tests | Done |
| 3 | Evaluation set, scorer, runner | Done: 50 questions with verified gold SQL |
| 4 | Baseline run, variants A–D, glossary and variant E, held-out numbers, report | In progress: on the dev split, three runs each at temperature 0 with one model, A scores 30, 30, 29 of 31, B 31, 31, 31 and D 31, 30, 31. On the held-out split A, B and D all score 19/19 in three runs each: the evaluation is at its ceiling and cannot rank the variants on accuracy. On the dev split of a harder set (14 questions), A scores 13, 13, 12, B 14, 13, 14 and D 14, 14, 14: no separation on accuracy there either. Variants F and G (schema card without the dbt documentation) show what it is worth: without it and without notes the agent runs out of steps on the scd2 questions; the notes alone make up for it. Hard held-out split run for A, B, D, F, G: with one mis-scored question corrected, F 79%, A 90%, G 95%, B 98%, D 100% of 42 answers. Variants C (smaller model) and E (glossary) not run |
| 5 | README with results and failure analysis; static results page (recorded runs, no live calls); portfolio card on vvizh | Done: README, the export (`export/agent.json`), the page at [warehouse.vvizh.com/pharmacy/agent/](https://warehouse.vvizh.com/pharmacy/agent/) ([ADR 0004](adr/0004-results-page-on-the-warehouse-site.md)) and the card on vvizh.com, all on 2026-12-21 |

## Live demo (open since 2026-12-21)

A form on the agent page that runs the agent on a visitor's question. Spec: [specs/live-demo.md](specs/live-demo.md); decision: [ADR 0005](adr/0005-a-demo-service-that-runs-the-evaluated-agent.md).

| Step | Scope | Status |
| --- | --- | --- |
| 0 | Decisions and ADRs | Partly: build it, approach A (ADR 0005). Open: host, budget and price, storing questions, Turnstile; ADRs in the other two repos |
| 1 | Marts-only DuckDB artefact from pharmacy-warehouse | Script written there and the file built locally; all 50 gold queries run on it. Published as release [`marts-v1`](https://github.com/imam-db/pharmacy-warehouse/releases/tag/marts-v1) |
| 2 | `service/`: event stream, limits, tests | Done on branch `feat/live-demo-service`, with a scripted model, and one real question through the local service (8,845 tokens, 7.0 s) |
| 3 | Container image and deploy | Host: Cloudflare Containers (ADR 0006). Deployed 2026-12-21 by Workers Builds to `https://pharmacy-sql-agent-demo.imam0067.workers.dev`: the image built on the first try. The container started and answered on the first real question |
| 4 | Front door Worker | Deployed, open since 2026-12-21. Checked live while closed: `/status`, 404, 403 without or with a foreign origin, the closed refusal, CORS preflight. Open: one example question answered end to end from the owner's browser (Turnstile, container start, streaming). Not exercised live: the per-visitor and daily limits, the busy and error paths |
| 5 | Form on the agent page | Done in vvizh-warehouse: on the page since 2026-12-21 |
| 6–7 | Hand tests, launch with a low budget, write-up | Launched with 5 questions per visitor and 100 per day. The limits and the error paths have not been exercised live; no write-up yet |

## Project 2: retrieval over the warehouse documents, and an MCP server (spec drafted)

Spec: [specs/docs-retrieval-mcp.md](specs/docs-retrieval-mcp.md). A draft, not reviewed; nothing is built. Phase 0 is the review and the open decisions in its §12 (where the code lives, where embeddings come from).

## Future work (not scheduled)

- A published DuckDB artefact from pharmacy-warehouse, so CI here can run the gold SQL
- Few-shot example selection as an evaluation variant
