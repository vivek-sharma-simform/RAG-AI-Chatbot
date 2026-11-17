# tests/

Fast, deterministic tests that need no LLM. Quality tests that use LLM judges live in `evals/`.

| Folder | Scope |
| --- | --- |
| `unit/` | Chunkers, tools, guardrail rules, SQL validator, number parsing |
| `integration/` | API + agent against the docker compose stack with LLM calls mocked; chaos tests (tool timeout, 429, empty retrieval) |
