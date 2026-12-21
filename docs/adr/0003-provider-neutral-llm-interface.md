# 0003. A provider-neutral LLM interface

- Status: Accepted
- Date: 2026-12-21

## Context

The agent needs a model with tool calling. The owner has not chosen a provider and does not want the code tied to one. The evaluation also compares models (spec §8), which is easier when switching model or provider is a configuration change.

## Decision

The agent loop depends on a small interface of its own, not on a vendor SDK:

- `loop.py` talks to an `LLMClient`: it sends the system prompt, the message history and the tool definitions, and gets back text or tool calls plus token usage, all in the repo's own plain data classes.
- The first (and for now only) real client speaks the **OpenAI-compatible Chat Completions format** over HTTP, because most providers and gateways offer it. It is configured entirely by environment variables: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`.
- No vendor SDK and no agent framework are dependencies. The HTTP client is a general one.
- Prices are not known to the code. Each evaluation variant states the input, cached-input and output price of its model, and cost is computed from those and the reported token counts.
- The tests use a scripted fake `LLMClient`; nothing in CI knows a provider exists.

## Options considered

- One vendor's SDK used directly in the loop: the least code and access to every feature of that vendor, but the provider becomes a rewrite instead of a setting, and the owner has not picked one.
- A multi-provider library or agent framework: provider switching for free, but it hides the loop and the wire format, which are what this project is for.
- An interface with one adapter per vendor from the start: more neutral on paper, but it is code for providers nobody has chosen. A second adapter can be added behind `LLMClient` when a provider needs one.

## Consequences

- Any provider with an OpenAI-compatible endpoint works by changing three variables; one without it needs a new adapter, not a new loop.
- Features outside the common format are not used: vendor-specific prompt caching controls, structured output modes, server-side tools. Where a provider caches prompts automatically, the saving shows up in the usage figures; the code does not depend on it.
- The structured final answer (spec §4) cannot rely on a vendor's schema enforcement. It is requested as a final tool call and validated in code.
- "OpenAI-compatible" differs in details between providers (usage fields, parallel tool calls, error shapes). The adapter must tolerate missing usage fields, and the first run against a new provider is a manual check.
- Retries, timeouts and backoff are written here instead of inherited from an SDK.
