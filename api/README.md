# api/

FastAPI gateway between the UI and the agent. `uv run uvicorn api.main:app --reload`; docs at
http://localhost:8000/docs.

| Route | Does |
| --- | --- |
| `POST /chat` | The answer as Server-Sent Events (below) |
| `POST /feedback` | Thumbs up/down (+ optional comment, PII-masked) stored as a `user_feedback` score on the answer's Langfuse trace |
| `GET /sources/{doc}.pdf` | The cited report (manifest-listed files only), so citations open at `#page=N` |
| `GET /health`, `GET /ready` | Process up; Qdrant and Postgres reachable |

## `/chat` events, as they happen

| Event | Data | When |
| --- | --- | --- |
| `guard` | `pii_masked` (e.g. `["<EMAIL>"]`), masked `question` | First: what the PII gate removed |
| `memory` | `original`, `question` (standalone), `changed`, `turns` | When earlier turns were sent: how a follow-up was understood |
| `llm` | `call`, `model`, `fallback_from`, tokens in/out, `seconds`, `usd`, `retries` | After each model call |
| `step` | `node` plus what it decided: router `route`/`reason`/`plan`/`tools`; execute counts, passages, figures; reflection `verified`/`feedback` | As each graph node finishes |
| `tool` | `vector_search`: query, filters, candidates, reranked, kept chunks with scores and excerpts; `sql_query`: values with source pages; `calculator`: formula and result | After each tool call |
| `reset` | `attempt` | The writer starts a draft (attempt > 1 is a rewrite) |
| `token` | `text` | The next piece of the answer, streamed from the model as it writes |
| `traced` | `trace_id`, `url` | The Langfuse trace is written |
| `answer` | `behavior`, `answer`, `citations`, `trace_id`, `trace_url`, `verified`, `disclaimer` | The final answer |
| `error` | `detail` (plain reason and what to do), `cause` (error type, provider and its own message, keys masked) | Instead of `answer` |
| `done` | | Always last |

Streaming: the writer calls the model with `stream=True` and a JSON schema; `core.llm.partial_string` pulls the growing `answer` field out of the partial JSON, and nodes send events through LangGraph's `custom` stream mode (`core.llm.emit`).

Request body: `question`, optional `session_id`, and optional `history`: up to 3 earlier `{question, answer}` pairs, oldest first. The server stores nothing; the UI keeps the conversation.

## Behaviour

- **Follow-ups:** with `history`, one small model call (`agent/nodes/contextualize.py`, prompt `agent/prompts/contextualize.md`) rewrites the follow-up into a standalone question ("And in FY2024?" -> "What was TCS consolidated revenue in FY2024?"), resolving references only, the most recent turn first. Earlier turns are PII-masked like the question. First questions cost no extra call, and the evals' single-turn cases are unaffected; golden cases pos-093, pos-094 and neg-065 (an advice follow-up must still be refused) cover it.
- **Tracing never breaks an answer:** if Langfuse is down or rejects the keys, the trace link is dropped and the answer still arrives.

- **Bring your own key (mandatory):** `X-Groq-Key` is required (401 without it) and `X-Gemini-Key` is an optional fallback. They are used for that request's model calls only (`core.llm.user_keys(only=True)`), never stored, logged or traced (key-shaped strings are masked in traces), and the server's own keys are never used for visitors, not even as a fallback. `REQUIRE_USER_KEYS=false` answers with the server's keys instead (local testing).
- **Fallbacks:** `core.llm.structured` moves to the next model in `LLM_FALLBACKS` (Groq -> Gemini) at once on a rate limit and after two tries on an outage, overload (503) or timeout; the trace records `fallback_from`. `tests/unit/test_llm.py` has the provider-outage test.
- **Retries when a person is waiting:** 1, 2, 4, 8, 15, 15 s (45 s at most), then the real reason. Evals and scripts (no visitor keys) keep 15 s waits for up to 10 minutes, so their results don't depend on luck.
- **Daily caps fail fast:** a "per day" rate limit with nothing left to fall back to returns a clear message at once.
- **Unverified answers are flagged:** if reflection still rejects the draft after 2 rewrites, the last draft is sent with `verified: false` and the UI warns the reader.
- **Errors** are `application/problem+json` without stack traces; stream failures become an `error` event. Every response carries `X-Request-ID`.

## Later

- Auth (Supabase JWT), per-user rate limits and the daily token budget, and the semantic cache (Redis; company- and year-aware so FY2024 and FY2025 never share an answer) come with the deployment (Phase 9).
