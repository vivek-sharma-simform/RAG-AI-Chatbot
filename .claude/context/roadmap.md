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
Phase 0: in progress (branch `chore/phase-0-setup`).
