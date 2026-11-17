# Agentic patterns used

| Pattern | Meaning | Where |
| --- | --- | --- |
| Agent loop | Think -> act (tool) -> observe -> repeat until done | Whole graph |
| Step budget | Hard cap: 8 steps per query | Graph config |
| Router | Classify the query into `text_rag`, `sql`, `live`, `chitchat` or `refuse` | `nodes/router` |
| Query decomposition | Split a complex question into sub-questions | `nodes/planner` |
| Planner-executor | Plan steps, run them, replan if a step fails | `nodes/planner`, `nodes/supervisor` |
| Tool calling | Model emits name + args; code validates and runs | `tools/` |
| Corrective RAG (CRAG) | Grade chunks: relevant -> keep; irrelevant -> web search; partial -> rewrite + retrieve again | `nodes/grader` |
| Self-RAG / reflection | Split the draft into claims, check each against sources, cut or regenerate unsupported ones | `nodes/reflection` |
| Multi-agent supervisor | Supervisor delegates to research, quant and live agents; writer assembles | `nodes/supervisor` |
| Short-term memory | Per-thread state | Postgres checkpointer |
| Long-term memory | User preferences (units, favourite companies), never raw chat | `memory/` |
| Human-in-the-loop | `interrupt` before costly/ambiguous plans; resume from checkpoint | `graph/` |
| Structured output | Pydantic schema for every node decision | All nodes |

## Implementation rules
- Each node: pure function `state -> partial state`, typed with Pydantic/TypedDict.
- Each node emits a Langfuse span.
- Tools validate args, enforce limits, return JSON, and never raise into the graph; return a structured error instead.
- Retry loops (CRAG rewrite, reflection) count toward the step budget.
- When the budget is hit, return a clear partial answer, not an exception.
