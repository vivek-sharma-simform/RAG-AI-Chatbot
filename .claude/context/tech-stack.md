# Tech stack (free tiers)

| Layer | Primary | Backup |
| --- | --- | --- |
| Language / tooling | Python 3.12, uv (uv.lock), ruff, mypy, pytest, pre-commit | - |
| LLM | Groq (open models) | Gemini free tier, OpenRouter free models, Ollama (local) |
| LLM gateway | LiteLLM (fallbacks, cost tracking) | - |
| Embeddings | BGE / Nomic via fastembed, run by qdrant-client (local) | Gemini, Jina |
| Reranker | bge-reranker-base (local) | Cohere trial |
| PDF parsing | Docling | PyMuPDF, Unstructured |
| Vector DB | Qdrant Cloud (hybrid dense + sparse) | Supabase pgvector, Chroma |
| Relational DB | Supabase / Neon Postgres | - |
| Cache / rate limit | Upstash Redis | - |
| Orchestration | LangGraph | LlamaIndex Workflows |
| Backend | FastAPI + SSE | - |
| Frontend | Streamlit / Chainlit -> Next.js on Vercel | - |
| Guardrails | LLM Guard, Presidio, NeMo Guardrails or Guardrails AI, Llama Guard | - |
| Observability | Langfuse (cloud hobby or self-hosted) | Arize Phoenix, LangSmith |
| Evaluation | RAGAS, DeepEval, DeepTeam (red team) | promptfoo (needs Node 20+), garak, PyRIT |
| Monitoring | Sentry, Grafana Cloud, UptimeRobot | - |
| CI/CD | GitHub Actions, GHCR | - |
| Hosting | Streamlit Community Cloud (free, no card) | Docker image on Cloud Run or HF Spaces (paid since 2026) |
| Secrets | GitHub Secrets, Doppler | - |
| IaC | Terraform (optional) | - |

## Rules
- Free-tier quotas change; verify before relying on one.
- All LLM calls go through LiteLLM with the fallback chain Groq -> Gemini -> OpenRouter.
- The judge model must be a different family from the generator model.
- Keep providers behind interfaces so any layer can be swapped for its backup.
