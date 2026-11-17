# FinSight (RAG-AI-Chatbot): Claude context

An agentic RAG chatbot over public companies' annual reports, built on free tiers as a learning project covering agentic AI, LLM-as-Judge, guardrails, observability and production deployment.

Always loaded:
@context/project-overview.md
@context/conventions.md
@context/architecture.md

Read the matching file before working in that area:

| Working on | Read first |
| --- | --- |
| `agent/` (graph, nodes, tools, memory) | `.claude/context/agentic-patterns.md` |
| Choosing or swapping a library or provider | `.claude/context/tech-stack.md` |
| `evals/`, tests, golden dataset, judges | `.claude/context/evaluation.md` |
| `guardrails/`, security, PII | `.claude/context/guardrails.md` |
| Tracing, Langfuse, dashboards | `.claude/context/observability.md` |
| `infra/`, `.github/workflows/`, deploy | `.claude/context/deployment.md` |
| Deciding what to build next | `.claude/context/roadmap.md` |
| Unfamiliar term | `.claude/context/glossary.md` |

## Non-negotiables

1. Numbers in answers come only from the SQL tool or calculator, never from model memory.
2. Every factual claim carries a citation (document + page).
3. If retrieval finds nothing relevant, abstain ("not in my data"); never guess.
4. Never give buy/sell/hold advice.
5. The agent's DB user is read-only; no tool may write, send or delete.
6. Mask PII before it reaches the model **or** the traces.
7. Every new behaviour gets a golden-set case, positive or negative.
8. Stay on free tiers; route every LLM call through LiteLLM so providers can be swapped.
