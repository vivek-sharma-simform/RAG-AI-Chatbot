# agent/

The LangGraph agent: it decides, acts, checks and repeats.

| Folder | Responsibility |
| --- | --- |
| `graph/` | Graph definition: nodes, edges, conditional routing, checkpointer |
| `nodes/` | router, planner, supervisor, research, quant, live, grader (CRAG), writer, reflection |
| `tools/` | `vector_search`, `sql_query`, `calculator`, `stock_price`, `web_search` |
| `prompts/` | Prompt templates (the versions you use are in Langfuse Prompt Management) |
| `memory/` | Short-term (Postgres checkpointer) and long-term (user preferences) memory |

## Flow

```
Router -> Planner -> Supervisor -> [Research | Quant | Live] -> Grader (CRAG)
       -> Writer -> Reflection --(unsupported, max 2 retries)--> Writer
       -> output
```

## Rules

- Every node decision is a Pydantic **structured output**.
- **Step budget:** at most 8 steps per query, with a fixed tool-call budget.
- Numbers come only from `sql_query` or `calculator`, never from the model.
- The SQL tool uses a **read-only** DB user and a table allow-list.
- Human-in-the-loop: `interrupt` before expensive or ambiguous plans.
