# Spec: a live demo, "ask the warehouse"

Status: **Live since 2026-12-21 at [warehouse.vvizh.com/pharmacy/agent/](https://warehouse.vvizh.com/pharmacy/agent/#demo): deployed and open; one example question answered end to end from the owner's browser. The refusal paths and the limits have not been exercised against the live service** · Host: Cloudflare Containers ([ADR 0006](../adr/0006-the-demo-runs-on-cloudflare-containers.md)) · Decisions still open: §12, items 4 to 6 · Created: 2026-12-21 · Related: [text-to-sql-agent.md](text-to-sql-agent.md), [ADR 0003](../adr/0003-provider-neutral-llm-interface.md), [ADR 0004](../adr/0004-results-page-on-the-warehouse-site.md)

## 1. Goal

A visitor to [warehouse.vvizh.com/pharmacy/agent/](https://warehouse.vvizh.com/pharmacy/agent/) types a question, watches the agent work step by step, and gets the answer with the SQL that produced it.

Today the page only replays recorded runs. The agent itself runs from the command line, on the owner's laptop, with the owner's key. This spec is what it takes to let strangers run it.

What the demo is for:

| Visitor | What they should take away |
| --- | --- |
| A recruiter or client | It is real: a question they chose is answered in front of them, with the query shown |
| An engineer | The same loop and guard that were evaluated are running, with limits that make it safe to expose |

What it is not: a product, a chat (one question, no memory), or a new source of evaluation numbers. An answer given here has no known answer to be checked against, and the page says so.

## 2. Scope

**In:**

- A small web service that runs the existing agent on one question and streams its steps.
- A front door that decides who may ask, how often, and when the demo is closed for the day.
- A form on the agent page of the warehouse site, with the steps and the answer shown as they arrive.
- A warehouse file the service can read: the marts only, published by pharmacy-warehouse.

**Out:**

- Follow-up questions, history, accounts.
- Any change to the agent's prompt, tools or guard for the demo's sake. If the demo needs it, the agent needs it, and it is evaluated first.
- Visitors bringing their own key or their own data.
- Recording visitors' questions for evaluation (§8).

## 3. The design decision: where the SQL runs

Three ways to build it. This is the choice everything else follows from.

| | A. Service runs the agent | B. Browser runs the SQL | C. Browser runs everything |
| --- | --- | --- | --- |
| Loop and guard | The Python that was evaluated, unchanged | Rewritten in JavaScript | The Python, under Pyodide |
| SQL runs | On the server, DuckDB read-only | In the visitor's browser, DuckDB-WASM | In the browser |
| Key | Server secret | Server secret, behind a proxy | Needs a proxy anyway |
| Visitor downloads | Nothing | DuckDB-WASM plus 21.5 MB of data | Pyodide, DuckDB-WASM and the data |
| Tool results | Trusted | Sent by the client, so they can be forged | Forged as easily |
| Needs | A host that runs a container | A proxy only | A proxy only |

**Proposed: A.** The number on the page says "the agent answers 42 of 42". Only A runs that agent. B is a second implementation of the loop and of the guard, which would have to be tested as carefully as the first and would still not be what was measured. B also lets a client send any text as a "query result", which turns the proxy into a general-purpose model endpoint paid for by the owner.

The cost of A is a server. It is small: the service is idle almost always, the marts are 21.5 MB as Parquet (measured from the current warehouse; twelve tables, the largest `fct_sales_line` at 11.9 MB), and one question takes ten to twenty seconds of mostly waiting for the model.

An earlier sketch of this idea, in conversation, suggested B. It is not proposed here, for the reasons above.

## 4. Architecture

```mermaid
flowchart LR
  V["Visitor's browser\n/pharmacy/agent/"] -->|"POST /ask\n(question, challenge token)"| F
  subgraph edge["Front door (Cloudflare Worker)"]
    F["Check the challenge\nper-visitor limit\ndaily budget\nkill switch"]
  end
  F -->|"shared secret"| S
  subgraph svc["Agent service (container)"]
    S["run_agent()\nunchanged loop"] --> G["SQL guard"]
    G --> D[("marts.duckdb\nread-only, in the image")]
  end
  S -->|"OpenAI-compatible API\nLLM_API_KEY"| M["Model provider"]
  S -.->|"steps, as they happen"| F -.-> V
```

Two pieces, because they have different jobs and different hosts:

- **The front door** says no. It runs at the edge, costs nothing when it refuses, and holds the counters. It never sees the model key.
- **The service** says yes. It holds the key and the data, accepts requests only from the front door, and has no state.

### 4.1 The service

- New folder `service/` in this repo: one ASGI app, importing `agent.loop.run_agent`, `agent.tools.ToolBox` and `agent.llm.OpenAICompatClient` as the CLI does. Its dependencies are an optional extra, so the agent itself stays at four.
- `POST /ask` with `{"question": "..."}` returns a stream of server-sent events:

  | Event | Data |
  | --- | --- |
  | `step` | tool, SQL or table, then columns, at most five rows and the row count, or the error: the same shape as a step in `export/agent.json` |
  | `answer` | text, final SQL, assumptions, `cannot_answer`, stop reason |
  | `usage` | model, tool calls, tokens, seconds |
  | `error` | a message safe to show: never a stack trace, a path, or anything from the provider's response |

- The loop is not changed. The service wraps the toolbox to emit each step and wraps the model client to enforce the deadline ([ADR 0005](../adr/0005-a-demo-service-that-runs-the-evaluated-agent.md)).
- One question at a time per request, no session. Variant D (documentation and notes, schema in the prompt): it is the one that answered every hard held-out question and it uses the fewest tool calls.
- Limits inside the service, on top of the agent's own (8 tool calls, the SQL guard's row cap and timeout): a question of at most 300 characters, a token budget per question lower than the CLI's 150,000 (proposed 60,000; the measured mean is 13,000 to 20,000), an overall deadline of 60 seconds, and at most two questions in flight (a third gets `429 busy`, it is not queued). The request body is at most 4 KB.
- `GET /health` for the host. No other route.
- The same model the evaluation used, at temperature 0, so the page's numbers describe what the visitor is using.

### 4.2 The data

The service needs the marts and nothing else: no raw layer, no staging.

- pharmacy-warehouse publishes a marts-only DuckDB file as a release asset, with its checksum. This is already on that repo's and this repo's lists of future work ("a published DuckDB artefact"), and it also lets CI here run the gold SQL.
- The service's image downloads it at build time, by tag and checksum, and opens it read-only. A new warehouse means a new image.
- The data is synthetic and already public as aggregates. Row-level data becomes public with this artefact: that is a decision for pharmacy-warehouse and is recorded there (§10, step 1).

### 4.3 The front door

A Cloudflare Worker on a subdomain of `vvizh.com` (the zone is already there). In order:

1. **Kill switch.** One variable turns the demo off; the page then shows the recorded runs only.
2. **Origin.** Only `https://warehouse.vvizh.com` may call it.
3. **Challenge.** A Turnstile token, verified server-side, before anything else is spent.
4. **Per-visitor limit.** Proposed: five questions per day per address.
5. **Daily budget.** Proposed: 100 questions per day in total. When it is spent the demo closes until the next day, and says so.
6. Forward to the service with a shared secret, and pass the stream back.

As built ([ADR 0006](../adr/0006-the-demo-runs-on-cloudflare-containers.md)): the Worker does steps 1 to 3; a Durable Object does 4 to 6, keeps the counters in its own storage, and owns the container, which has no address of its own. The shared secret is made by the Durable Object at each container start. A visitor is counted by a hash of the address and the day, deleted the next day; the day turns over at midnight in Jakarta. `GET /status` tells the page whether the demo is open.

A refusal is a normal response with a reason the page can show ("The demo has answered its 100 questions for today"), not an error.

### 4.4 The page

In the vvizh-warehouse repo, on `/pharmacy/agent/`, above the recorded runs:

- A text field, a button, and four or five example questions as buttons. Examples come from the development questions only, and include one the agent is known to get wrong.
- Steps appear as they arrive, rendered like the recorded runs. Then the answer, the final SQL and the assumptions.
- A fixed note under every answer: this answer was not checked; the evaluation above is how often answers like it are right; read the SQL.
- Without JavaScript, or when the demo is closed, the section says so and points at the recorded runs. Nothing else on the page changes.

This is the first JavaScript on that site beyond optional chart tooltips, and the first time it calls a service. It needs an ADR there (§10, step 0).

## 5. What can go wrong, and what stops it

| Risk | What stops it |
| --- | --- |
| The key leaks | It exists only as a secret of the service. It is never sent to the browser, never logged, never in an error message. The service accepts calls only from the front door |
| Someone runs up the bill | Challenge, per-visitor limit, daily budget, token budget per question, and a spending cap set at the provider as the last line. The worst day is bounded (§7) |
| The demo is used as a free model | The model only ever sees one short question inside the agent's prompt, and its only way to reply is the `answer` tool. Tool results come from the service, not the visitor |
| A question tries to change the instructions | It can make the answer wrong or silly. It cannot reach anything: the tools are three read-only lookups, and the guard does not depend on the model behaving |
| Harmful SQL | The guard is unchanged: one SELECT, marts only, read-only file, no file or network access, row cap, timeout |
| A wrong answer that reads well | Cannot be prevented, and the evaluation shows it happens. The SQL and assumptions are always shown, the answer is labelled unchecked, and one example question demonstrates the failure on purpose |
| Offensive output attributed to the site | Answer length is capped; the model is asked about a pharmacy's sales. Residual risk is accepted and the kill switch exists |
| The provider is slow or down | Deadline of 60 seconds, then a plain message. The recorded runs are still there |
| The page promises more than the demo does | The demo is one model at one moment. The page keeps saying which model, and that it is the evaluated one |

## 6. Privacy

- The question is sent to the model provider. The page says so next to the field, and asks visitors not to type personal information.
- **Proposed: the question text is not stored.** The service and the front door log counts, token usage, the stop reason and the duration, with no address and no text.
- The alternative, keeping questions for thirty days to learn what people ask and where the agent fails, is more useful and needs a notice on the page. It is an open decision (§12).
- No cookies. Turnstile is loaded only when the visitor focuses the field.

## 7. Cost

There are no prices in this repo: the evaluation never recorded cost. So this is a bound, not an estimate.

- Worst case per question: the token budget, 60,000 tokens.
- Typical per question: 13,000 to 20,000 tokens, most of it the prompt, of which the provider reported 83% of the input tokens as cached across the nine recorded runs.
- Worst case per day: 100 questions × 60,000 = 6 million tokens. Typical full day: about 2 million.
- In money: those numbers times the provider's price. **The owner fills this in before launch** (§12), and sets a monthly spending cap at the provider that a bad month cannot exceed.
- Hosting: a container that scales to zero and a Worker within the free allowance are both expected to cost little or nothing at this volume. To be confirmed for the chosen host in step 0, not assumed.

## 8. What the demo must not change

- The held-out questions stay out of everything a visitor can reach: the prompt has none today, and the example buttons use development questions.
- Visitors' questions are not added to the question sets. A question that exposes a failure is a reason to write a new one by hand, with a known answer.
- No number on the page is updated from the demo. The evaluation is the only source of accuracy figures.

## 9. Testing

- **Service, with the fake model client** the loop tests already use: the event stream for a normal run, a run with a SQL error, a refusal, and a run that hits the step limit; the 300-character limit; the deadline; the concurrency limit; that no response or log line contains the key, a file path or a provider message.
- **Service, guard unchanged:** the existing guard tests run against the service's connection, opened on the published artefact.
- **Front door:** each refusal in §4.3 in order; counters reset at the day boundary; a request without the shared secret never reaches the service.
- **Page:** renders the stream; survives a refusal, a dropped connection and a closed demo; is unchanged with JavaScript off. The site's existing build tests still pass.
- **Before launch, by hand:** ten real questions end to end on the deployed stack, including one that should be refused and one prompt-injection attempt; then the daily budget lowered to two to see the demo close and reopen.
- **Not tested here:** accuracy. That is what the evaluation is for.

## 10. Work steps

| Step | Scope | Repo |
| --- | --- | --- |
| 0 | Owner's decisions (§12). ADRs: here, that this repo now hosts a service (it changes ADR 0004's "this repo's part ends at the export"); in vvizh-warehouse, JavaScript and a service call on one page; in pharmacy-warehouse, publishing row-level marts. Confirm the host's limits and prices | all three |
| 1 | Marts-only DuckDB artefact as a release asset with a checksum. **Script written and the file built locally (46.7 MB, 12 tables); all 50 gold queries run on it. Published 2026-12-21 as release [`marts-v1`](https://github.com/imam-db/pharmacy-warehouse/releases/tag/marts-v1); the download matches the checksum in the `Dockerfile`** | pharmacy-warehouse |
| 2 | `service/`: the app, the event stream, limits, tests with the fake client; run locally against a real model. **Done.** One real question was run through the local service on 2026-12-21: one tool call, an answer with SQL and assumptions, 8,845 tokens, 7.0 seconds | pharmacy-sql-agent |
| 3 | Container image and deploy to the chosen host, key as a secret, not yet reachable from the page. **`Dockerfile` written, not built** (no Docker on the owner's laptop; Workers Builds builds it). Not deployed | pharmacy-sql-agent |
| 4 | Front door Worker: challenge, limits, budget, kill switch, tests. **Written; logic tested in Node; configuration validated by Wrangler. Not deployed** | pharmacy-sql-agent |
| 5 | The form and stream on `/pharmacy/agent/`, behind a flag | vvizh-warehouse |
| 6 | Hand tests on the deployed stack, then launch with a low budget (20 a day) for a week | all |
| 7 | Raise the budget or leave it; write up what was learned in the README | pharmacy-sql-agent |

Every deploy and every change that spends money is asked first.

## 11. Done criteria

- [ ] A visitor can ask a question on the page and sees the steps, the answer, the SQL and the assumptions.
- [ ] The agent code that runs is the code that was evaluated: no fork of the loop, the tools or the guard.
- [ ] The key is in exactly one place, and a test proves it is not in any response.
- [ ] A day's spending cannot exceed a number the owner chose, enforced in two places (front door and provider).
- [ ] With the demo switched off, the page is exactly as useful as it is today.
- [ ] The page states that answers are unchecked, which model answers, and what is sent to the provider.

## 12. Decisions the owner needs to make

1. ~~Build it at all, now?~~ Decided 2026-12-21: build it.

   The original wording, for the record: **Build it at all, now?** It is three repos, two deployed pieces and a recurring cost, and most of the work is deployment, limits and cost control rather than agent design. That is real AI engineering, and it is not in projects 2 and 3 as planned. The alternative is to leave the page as recordings and move on.
2. ~~Approach A or B~~ Decided with the go-ahead: A, recorded as [ADR 0005](../adr/0005-a-demo-service-that-runs-the-evaluated-agent.md).
3. ~~The host for the service.~~ Decided 2026-12-21: Cloudflare Containers ([ADR 0006](../adr/0006-the-demo-runs-on-cloudflare-containers.md)). Compared in §12.1; Cloud Run was proposed.
4. **The budget:** five per visitor and 100 per day, as proposed, or other numbers. And the price per token of the provider, so §7 becomes a figure.
5. **Store question text or not** (§6). Proposed: not.
6. **Turnstile** as the challenge, or none and rely on the limits. Proposed: Turnstile.

### 12.1 Host comparison

What the service needs: one small container (Python, DuckDB, a marts file of a few tens of MB), awake only while a question runs, able to hold a streamed response for up to 60 seconds. At the proposed budget of 100 questions a day and 7 to 20 seconds each, that is at most about 17 hours of running time a month.

Read from the vendors' documentation and pricing pages on 2026-12-21. Where their own pages disagree, it is said.

| | Cloud Run | Cloudflare Containers | Fly.io |
| --- | --- | --- | --- |
| Maturity | Generally available for years | Open beta | Generally available |
| Idle cost | None: with request-based billing an instance is charged only while it handles requests, starts or shuts down | None once the instance sleeps; it sleeps after a timeout, 10 minutes by default and configurable. Memory is billed for the whole time it is awake, CPU only when used | A stopped machine costs its disk only, $0.15 per GB a month |
| Included usage | Per month: 180,000 vCPU-seconds, 360,000 GiB-seconds, 2 million requests (pricing page, stated for us-central1; another Google page says 240,000 vCPU-seconds) | On the Workers Paid plan: 375 vCPU-minutes and 25 GiB-hours of memory a month. The Free plan shows no container usage | $5 of usage on the Free plan, per the pricing docs; it is an allowance, not a cap |
| This service, per month | Inside the included usage, so expected to be $0 | The Workers Paid plan ($5), plus memory beyond 25 GiB-hours if the instance stays awake long after each question | Roughly $1 to $4 for one small shared machine that stops when idle |
| Streaming | Supported without configuration; request timeout 5 minutes by default, up to 60 | Through the Worker that owns the container | Supported |
| Cold start | Not checked | "Often 1 to 3 seconds", per the FAQ | Not checked |
| Reachable from the internet | Yes, at its own URL; the shared secret is what protects it | No: only the Worker can reach it. The shared secret becomes a second lock, not the only one | Yes, at its own URL |
| New account for the owner | Google Cloud, with a billing account | None; a plan upgrade | Fly.io |

Not verified: whether Cloud Run's included usage applies in full in the Jakarta region; overage rates on Cloudflare Containers; cold-start times on Cloud Run and Fly.io with this image. None of the three has a hard spending cap in what was read; Fly.io says so outright. The cap that matters stays at the model provider.

**Proposed: Cloud Run.** It is the only one expected to cost nothing at this volume, it is the most mature, and the service needs nothing from it beyond running a container.

**The case for Cloudflare Containers:** the service would not be on the internet at all, which is a real security gain, and everything would be with one vendor the owner already uses. Against it: open beta, and a fixed $5 a month for a demo.

The service itself does not depend on the choice: it is a container that reads its configuration from the environment.

## 13. Not decided here

- Whether the demo should let the visitor pick a variant, to see the agent fail without documentation. Attractive, and it doubles the surface. Later.
- A second model. The page's numbers are for one.
