# Architecture

## Request path
```
UI (Streamlit/Next.js, Supabase Auth)
 -> FastAPI gateway: auth, rate limit, semantic cache (Upstash Redis), Langfuse trace
 -> Input guardrails: injection (LLM Guard), PII (Presidio), topic filter, Llama Guard
 -> LangGraph agent
      Router -> Planner -> Supervisor
        Research agent: Qdrant hybrid search + bge-reranker + CRAG grader
        Quant agent:    Postgres SQL (read-only) + calculator
        Live agent:     stock API + web search
      Writer -> Reflection (grounding check, max 2 retries)
 -> Output guardrails: citations, no advice, no PII/toxicity, schema
 -> SSE stream to UI with citations, agent steps, feedback buttons
```

## Offline / alongside
- **Ingestion:** Docling -> chunk -> embed -> Qdrant (text) + Postgres (tables); idempotent by document hash; GitHub Actions cron.
- **Observability:** Langfuse traces, prompt versions, scores, online judge.
- **CI/CD:** GitHub Actions -> eval gate -> Docker -> GHCR -> Cloud Run staging -> approval -> prod.
- **Monitoring:** Sentry, Grafana Cloud, UptimeRobot.

## Code map
| Path | Component |
| --- | --- |
| `core/` | Shared settings and helpers |
| `ingestion/` | Ingestion pipeline |
| `agent/graph/` | Graph wiring and checkpointer |
| `agent/nodes/` | One module per node |
| `agent/tools/` | Tool functions + schemas |
| `agent/prompts/` | Prompt templates |
| `agent/memory/` | Short- and long-term memory |
| `api/` | FastAPI app |
| `guardrails/{input,retrieval,output}/` | Three gates |
| `evals/` | Golden set, judge tests, red team, calibration |
| `infra/` | Docker, compose, Terraform |

## Data stores
| Store | Holds |
| --- | --- |
| Qdrant | Text chunk vectors + metadata (company, fiscal_year, section, page, doc_hash) |
| Postgres | Financial tables, LangGraph checkpoints, user preferences, feedback |
| Redis | Semantic cache, rate-limit counters |
| Langfuse | Traces, prompts, scores |
