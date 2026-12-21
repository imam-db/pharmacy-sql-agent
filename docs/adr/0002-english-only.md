# 0002. Code, docs and commit messages in English

- Status: Accepted
- Date: 2026-12-21

## Context

This is a public portfolio repo next to pharmacy-warehouse, which is English only (its ADR 0006). The warehouse data values are Indonesian.

## Decision

Everything written in this repo is in English: code, comments, prompts, docs, ADRs, the changelog and commit messages. Evaluation questions are in English. Data values stay Indonesian, as they are in the warehouse.

## Options considered

- Indonesian docs: easier for the owner, but inconsistent with the repo this one depends on and harder for most readers.
- Bilingual evaluation questions: interesting, but a second variable in the evaluation. Possible later as its own variant.

## Consequences

- The agent must map English questions to Indonesian data values (for example drug classes), which is why `describe_table` returns categorical values.
