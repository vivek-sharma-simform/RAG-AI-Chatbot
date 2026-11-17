# api/

FastAPI gateway between the UI and the agent.

| Folder | Responsibility |
| --- | --- |
| `routes/` | `POST /chat` (SSE stream), `POST /feedback`, `GET /health`, `GET /ready` |
| `middleware/` | Auth (Supabase JWT), per-user rate limit, request IDs, structured JSON logs |

## Behaviour

- **Semantic cache** (Upstash Redis): similar question -> cached answer, with an expiry.
- **Budget guard:** daily token cap per user and a global cap.
- **Resilience:** LiteLLM fallback chain (Groq -> Gemini -> OpenRouter), retries with backoff, timeouts.
- Every request opens a Langfuse trace tagged with user ID, session ID and release.
