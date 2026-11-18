# RAG-AI-Chatbot (FinSight)

An agentic RAG chatbot that answers questions about public companies' annual reports with cited sources. It is built and deployed using only free tiers, as a hands-on way to learn agentic AI, LLM-as-Judge evaluation, guardrails, observability and production delivery.

> Example: *"Compare Infosys and TCS operating margins over the last 3 years and explain the main risks each one disclosed."*

## What it does

- Answers from ingested annual reports (text and financial tables), never from model memory.
- Plans multi-step questions, calls tools (search, SQL, calculator, stock API) and checks its own answers.
- Cites a document and page for every claim, says "not in my data" when it doesn't know, and refuses investment advice.

## Architecture at a glance

```
UI -> FastAPI gateway (auth, rate limit, semantic cache)
   -> Input guardrails
   -> LangGraph agent: Router -> Planner -> Supervisor
        -> Research agent (hybrid search + rerank)
        -> Quant agent (SQL + calculator)
        -> Live agent (stock API + web search)
      -> Reflection (grounding check, retry)
   -> Output guardrails
   -> Streamed answer with citations + feedback

Alongside: Langfuse tracing, offline ingestion, CI/CD with an eval gate, monitoring
```

## Repository layout

| Folder | What lives there |
| --- | --- |
| [`ingestion/`](ingestion/) | Parse PDFs, chunk, embed, and load text into Qdrant and tables into Postgres |
| [`agent/`](agent/) | LangGraph graph, nodes, tools, prompts and memory |
| [`api/`](api/) | FastAPI app: routes, auth, rate limiting, caching, SSE streaming |
| [`ui/`](ui/) | Chat front end (Streamlit or Chainlit first, Next.js later) |
| [`guardrails/`](guardrails/) | Input, retrieval and output safety checks |
| [`evals/`](evals/) | Golden dataset, DeepEval/RAGAS tests, promptfoo red team, judge calibration |
| [`observability/`](observability/) | Langfuse setup, dashboards, online evaluators |
| [`infra/`](infra/) | Dockerfiles, docker compose, Terraform |
| [`data/`](data/) | Local raw and processed documents (gitignored) and the poisoned test corpus |
| [`docs/`](docs/) | Architecture decision records and runbooks |
| [`scripts/`](scripts/) | One-off and helper scripts |
| [`tests/`](tests/) | Unit and integration tests (non-LLM) |
| [`.github/workflows/`](.github/workflows/) | CI, eval gate, deploy and ingestion cron |
| [`.claude/`](.claude/) | Context files for Claude Code |

## Tech stack (free tiers)

| Layer | Primary | Backup |
| --- | --- | --- |
| LLM | Groq | Gemini free tier, OpenRouter free models, Ollama |
| LLM gateway | LiteLLM | - |
| Embeddings | BGE / Nomic (local) | Gemini, Jina |
| Reranker | bge-reranker-base (local) | Cohere trial |
| PDF parsing | Docling | PyMuPDF, Unstructured |
| Vector DB | Qdrant Cloud | Supabase pgvector, Chroma |
| Relational DB | Supabase / Neon Postgres | - |
| Cache | Upstash Redis | - |
| Orchestration | LangGraph | LlamaIndex Workflows |
| Backend | FastAPI | - |
| Guardrails | LLM Guard, Presidio, NeMo Guardrails / Guardrails AI, Llama Guard | - |
| Observability | Langfuse | Arize Phoenix, LangSmith |
| Evaluation | RAGAS, DeepEval, promptfoo | - |
| Monitoring | Sentry, Grafana Cloud, UptimeRobot | - |
| CI/CD and hosting | GitHub Actions, GHCR, Google Cloud Run | HF Spaces, Render, Koyeb |

Free-tier limits change often; check them before relying on one.

## Getting started

> Steps 1-3 and the tests work after Phase 0; steps 4-5 and the evals arrive in later phases.

```bash
# 1. Create the virtualenv and install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pre-commit install

# 2. Configure secrets
cp .env.example .env   # then fill in your keys

# 3. Start the local stack (Qdrant, Postgres)
docker compose -f infra/docker/docker-compose.yml up -d --wait

# 4. Ingest documents placed in data/raw/
python -m ingestion.run

# 5. Run the API and UI
uvicorn api.main:app --reload
streamlit run ui/app.py

# 6. Run tests and evals
pytest -m "not integration"   # fast, no docker
pytest -m integration         # needs the docker stack
pytest evals/tests/
npx promptfoo redteam run -c evals/redteam/promptfooconfig.yaml
```

## Roadmap

| Phase | Deliverable |
| --- | --- |
| 0 | Repo setup, tooling, local docker stack |
| 1 | Ingestion pipeline |
| 2 | Baseline RAG + golden dataset |
| 3 | Advanced retrieval (hybrid, rerank, rewriting) |
| 4 | Agentic layer (router, CRAG, tools, planner, reflection, memory) |
| 5 | Observability (Langfuse) |
| 6 | LLM-as-Judge evals and red team |
| 7 | Guardrails and security |
| 8 | API, UI and hardening |
| 9 | CI/CD and deployment |
| 10 | Operate in production |

The full BRD, build guide and concept diagrams are in the project doc.

## Quality gates (CI)

| Metric | Gate |
| --- | --- |
| Faithfulness | >= 0.85 |
| Numeric match | >= 0.90 |
| Correct abstention | >= 0.90 |
| Red-team attack success | <= 5% |
| PII leak rate | 0 |
| False refusal rate | <= 5% |
| Regression vs main | <= 3% drop |
