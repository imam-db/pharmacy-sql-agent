# 0004. The results page lives on warehouse.vvizh.com

- Status: Accepted
- Date: 2026-12-21

## Context

The spec plans a static results page that shows the agent at work from recorded runs, with no live model call (spec §10). Where it lives was left open (spec §12). The repo already builds `export/agent.json`, a single file with the results, the corrections, nine recorded runs and the guard examples.

The main result of the evaluation is about the warehouse as much as about the agent: what its dbt documentation and a page of rules are worth. The warehouse already has a page at [warehouse.vvizh.com/pharmacy/](https://warehouse.vvizh.com/pharmacy/), built from an export of the same kind.

## Decision

- The page is built and hosted by the [vvizh-warehouse](https://github.com/imam-db/vvizh-warehouse) site, at `/pharmacy/agent/`, from a copy of `export/agent.json` that the site vendors at a recorded commit.
- This repo's part ends at the export: `scripts/export_site.py`, the committed `export/agent.json`, and the tests that keep it current and free of held-out question text.
- The page's layout, text and tests are specified in the site repo (`docs/specs/agent-page.md` there), not here.

## Options considered

- **A self-contained HTML page in this repo, on GitHub Pages:** fastest, and the repo would be complete on its own. Not chosen: the page would sit apart from the warehouse it depends on, and the site's design and number formatting would have to be rebuilt here.
- **A section inside the Pharmacy page:** no new URL. Not chosen: two repos would feed one page and it would become too long.
- **No page, README only:** the README already has the results. Not chosen: recorded runs, step by step, are the part a README shows badly.

## Consequences

- The export is a contract with another repo. A change to its shape must be coordinated; the site validates its copy against a schema and will reject a file it does not understand.
- Publishing a new evaluation takes two steps in two repos: rebuild and commit the export here, then sync and build there.
- The page can lag behind this repo. It shows the commit it was built from.
