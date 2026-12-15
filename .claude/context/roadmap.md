# Roadmap (10 weeks, part-time)

Planned start: 2026-11-23. Planned production date: 2027-01-31.

| # | Phase | Dates | Done when |
| --- | --- | --- | --- |
| 0 | Setup | Nov 23-29 | `docker compose up` works; CI runs lint and tests |
| 1 | Ingestion | Nov 30-Dec 13 | Re-running ingestion adds zero duplicates |
| 2 | Baseline + golden set | Dec 7-20 | Baseline faithfulness/precision/recall recorded |
| 3 | Advanced retrieval | Dec 14-20 | Each change measured; deltas logged |
| - | Milestone: baseline metrics | Dec 20 | |
| 4 | Agentic layer | Dec 21-Jan 3 | Beats baseline on multi-hop; step budget enforced |
| 5 | Observability | Dec 28-Jan 3 | Latency and cost visible per release |
| - | Milestone: agent passes golden set | Jan 3 | |
| 6 | LLM-as-Judge evals | Jan 4-10 | Kappa >= 0.7; red-team report |
| 7 | Guardrails, security | Jan 4-17 | ASR <= 5%, PII leak 0, false refusal <= 5% |
| 8 | API, UI, hardening | Jan 11-24 | Provider-outage test passes; UI streams with citations |
| 9 | CI/CD, deploy | Jan 18-24 | A deliberately failing PR is blocked; prod URL live |
| 10 | Operate in prod | Jan 25-31 | One thumbs-down trace turned into a test and fixed |
| - | Milestone: production live | Jan 31 | |

Update the status here (or in the project doc's phase tracker) as phases complete.

## Current phase
Phase 9 (CI/CD, deploy) is next. Phase 8 (API, UI) is done on `feat/api`: its done-when checks pass (provider-outage fallback test; the UI streams answers with citations). Phase 7 stays open only for runs that need Groq's daily quota (100 requests a day per model): the red team and the router-fix verification on Groq.

## Status
| # | Status | Branch | Result |
| --- | --- | --- | --- |
| 0 | Done | `chore/phase-0-setup` (merged, PR #2) | Local stack, CI lint and tests |
| 1 | Done | `feat/ingestion` | Idempotent by document hash |
| 2 | Done | `eval/golden-set` | Golden set v1 (154 cases); retrieval and answer baselines |
| 3 | Done | `feat/advanced-retrieval` | Filters + reranker, each change measured (`evals/README.md`) |
| 4 | Done | `feat/agent` | Multi-step right behaviour 0.88 vs baseline 0.40; 8-step budget |
| 5 | Done | `feat/observability` | Self-hosted Langfuse: latency, cost, scores per release |
| 6 | Report pending | `eval/llm-judge` | Judge kappa 0.817 on 50 labels; DeepTeam red team built, first full run waits on Groq's daily quota |
| 7 | In progress | `feat/guardrails` | Presidio PII masking; false refusal baseline 7.4% (gate 5%); red team waits on Groq quota |
| 8 | Done | `feat/api` | FastAPI SSE gateway, Streamlit UI with token streaming and a live flowchart of each answer, bring-your-own-key, Groq -> Gemini fallback, problem+json errors with the real cause, unverified answers flagged |

Still open: the agent on the full golden set (Jan 3 milestone, limited by Groq's daily quota) and reranker latency (about 6 s per search on the laptop CPU; an int8 copy is 1.7x faster but lost 7 points of hit@5 on dev, so it was rejected; options left are a GPU or hosted reranker, or the semantic cache for repeat questions).

Moved to Phase 9 because they belong with the hosted services: auth, per-user rate limits and daily budgets, and the semantic cache (company- and year-aware, so FY2024 and FY2025 never share an answer).
