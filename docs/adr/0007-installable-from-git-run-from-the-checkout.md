# 0007. Installable from git, still run from the checkout

- Status: Accepted
- Date: 2026-12-22

## Context

The next project, retrieval over the warehouse documents with an MCP server, lives in its own repository (`pharmacy-docs-retrieval`, its ADR 0001). It needs this repository's model client, its SQL tools and their guard, and the development questions. The guard must exist once: a copy in a second repository is a second place to forget a fix.

Until now this repository was not installable (`[tool.uv] package = false`): it runs from its checkout, and the demo's image copies `agent/`, `service/` and `schema/` next to an environment that holds the dependencies only.

## Decision

The repository gains a build configuration (hatchling), so another project can depend on it from git at a pinned commit. The wheel holds the packages `agent` and `evals` and the schema card, which is placed inside `agent` and found there when the checkout's `schema/marts.json` is absent. The committed evaluation reports are left out.

`package = false` stays. In this repository `uv sync` still installs the dependencies only, the lock file is unchanged, and the image, the CI and the commands work as before.

No version is published to a package index. The pin is a commit.

## Options considered

- Copy the model client into the other repository and leave the SQL tools out: no change here, but the MCP server there would offer search only, and the comparison with this agent's variants could not be run.
- Import by path from the sibling folder: works on one laptop, not in CI.
- Turn this repository into an installed package everywhere (drop `package = false`): the image and the lock file would change for no gain to the demo.
- A third repository for the shared code: the cleanest boundary, and too much structure for two consumers.

## Consequences

- `agent` and `evals` are now an interface someone else imports. Renaming a module, a function another project uses, or the card's shape can break that project; it finds out when it moves its pin, not before.
- The wheel ships the question files, including the held-out split. They are already public in this repository; a consumer must keep to the rule that held-out text never reaches a prompt.
- `service/`, `frontdoor/`, `scripts/` and `tests/` are not in the wheel. The scripted test model (`tests/fakes.py`) is therefore not shared; a consumer writes its own against the `LLMClient` interface, or it is moved into `agent` later.
- CI builds the wheel, installs it into an empty environment and loads the card, so a broken package is caught here.
