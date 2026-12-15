"""The agent graph.

router -> (refuse | clarify) -> respond -> END
router -> execute -> writer -> reflection -> END
                       ^            |
                       +-- retry ---+   (at most 2 retries, within the step budget)

uv run python -m agent.graph.build "How much did HCLTech's revenue grow in FY2026?"
"""

import asyncio
import sys
from functools import cache
from typing import Any, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.graph.state import AgentState
from agent.nodes.execute import execute
from agent.nodes.reflection import reflection, retry_or_end
from agent.nodes.router import router
from agent.nodes.writer import respond, writer
from core.tracing import client, trace
from guardrails.input.pii import mask_text


def after_router(state: AgentState) -> str:
    return "respond" if state["plan"].route in ("refuse", "clarify") else "execute"


@cache
def build() -> CompiledStateGraph[AgentState, Any, AgentState, AgentState]:
    graph = StateGraph(AgentState)
    graph.add_node("router", router)
    graph.add_node("respond", respond)
    graph.add_node("execute", execute)
    graph.add_node("writer", writer)
    graph.add_node("reflection", reflection)
    graph.add_edge(START, "router")
    graph.add_conditional_edges("router", after_router, ["respond", "execute"])
    graph.add_edge("respond", END)
    graph.add_edge("execute", "writer")
    graph.add_edge("writer", "reflection")
    graph.add_conditional_edges("reflection", retry_or_end, {"writer": "writer", "end": END})
    return graph.compile()


async def ask(
    question: str,
    *,
    session_id: str | None = None,
    user_id: str | None = None,
    tags: list[str] | None = None,
) -> AgentState:
    """Run the agent on one question and return its final state, traced in Langfuse.

    PII is masked (Presidio) before the question reaches any model or trace.
    """
    question = mask_text(question)
    with trace("ask", question, session_id=session_id, user_id=user_id, tags=tags) as root:
        final = cast(AgentState, await build().ainvoke(
            {"question": question, "steps": 0, "retries": 0}
        ))  # fmt: skip
        reply = final["reply"]
        root.update(
            output=reply.model_dump(),
            metadata={"route": final["plan"].route, "steps": final.get("steps", 0),
                      "retries": final.get("retries", 0), "verified": final.get("verified")},
        )  # fmt: skip
        final["trace_id"] = root.trace_id
    return final


if __name__ == "__main__":
    final = asyncio.run(ask(" ".join(sys.argv[1:]), tags=["cli"]))
    client().flush()  # send the trace before the process exits
    print("route:", final["plan"].route, "| steps:", final["steps"],
          "| retries:", final.get("retries", 0), "| verified:", final.get("verified"))  # fmt: skip
    for step in final["plan"].steps:
        print("  step:", step.model_dump(exclude_none=True))
    reply = final["reply"]
    print(f"\n[{reply.behavior}] {reply.answer}")
    for c in reply.citations:
        print(f"  - {c.doc} p.{c.page}")
    print("trace:", client().get_trace_url(trace_id=final["trace_id"]))
