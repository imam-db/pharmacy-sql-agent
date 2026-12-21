# 0005. A demo service that runs the evaluated agent

- Status: Accepted
- Date: 2026-12-21

## Context

The results page ([ADR 0004](0004-results-page-on-the-warehouse-site.md)) replays recorded runs. The owner wants visitors to be able to ask their own question and watch the agent answer it ([spec](../specs/live-demo.md)). That means running the agent for strangers: a model key that costs money per question, and SQL written by a model on behalf of someone unknown.

ADR 0004 says this repo's part ends at the export. A live demo changes that: something has to run the agent, and it has to hold the key.

## Decision

- **This repo hosts a small service, `service/`, that runs the agent.** It imports the loop, the tools, the prompt and the guard as the CLI does. It does not copy or re-implement them.
- **The SQL runs on the server**, through the same guard, against a read-only copy of the marts. Nothing is executed in the visitor's browser.
- **The loop is not changed for the demo.** The service observes it from outside: it wraps the toolbox to report each step as it happens and wraps the model client to enforce a deadline. If the demo needs different behaviour from the agent, that is a change to the agent, and it is evaluated first.
- **The demo runs the configuration that was measured**: variant D, the evaluated model, temperature 0.
- **The service is not reachable directly.** It accepts requests only with a shared secret, from a front door that decides who may ask and how often. The service has no visitor-facing limits of its own beyond what protects one request: question length, token budget, deadline, concurrency.
- **The service is written on the standard library's HTTP server**, with no web framework. It serves two routes to one trusted caller, and the agent is synchronous.
- **ADR 0004 stands for the results page.** This ADR adds to it: the repo's part now also includes the service.

## Options considered

- **Run the SQL in the browser (DuckDB-WASM) behind a thin proxy for the model:** no server to run. Rejected: the loop and the guard would be rewritten in JavaScript, so the demo would not be the agent the page reports numbers for; and query results would come from the client, which lets anyone use the proxy as a general model endpoint at the owner's cost.
- **Run the Python agent in the browser (Pyodide):** the same code, no server for SQL. Rejected: a proxy is still needed for the key, the download is large, and the client still controls the tool results.
- **Add a streaming hook to `run_agent`:** simpler than wrapping. Rejected for now: wrapping needs no change to evaluated code. If the wrappers become awkward, a hook is a small change to make later, with the loop tests re-run.
- **A web framework (Starlette, FastAPI):** more robust against odd clients. Not chosen: the only client is the front door, and the dependency list of this repo is four packages on purpose. Revisit if the service ever faces the internet directly.

## Consequences

- The numbers on the page describe what the visitor uses, as long as the service is deployed from a commit whose agent code matches the evaluated one. A change to `agent/` after the evaluation means re-running it before deploying.
- There is now a secret in production (the model key) and a running cost. Both are bounded by the front door and by a spending cap at the provider; neither bound lives in this ADR.
- The standard library server is adequate behind the front door and not beyond it. The shared secret is what keeps that true.
- A visitor who closes the page does not stop a run in progress: the loop has no cancellation. The deadline bounds the waste.
- Step shaping is shared: `agent/steps.py` is used by the export and by the service, so a recorded step and a live step have one shape.
