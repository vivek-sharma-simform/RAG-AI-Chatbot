"""The agent graph.

router -> (refuse | clarify) -> respond -> END
router -> execute -> writer -> reflection -> END
                       ^            |
                       +-- retry ---+   (at most 2 retries, within the step budget)

uv run python -m agent.graph.build "How much did HCLTech's revenue grow in FY2026?"
"""

import asyncio
import re
import sys
from collections.abc import AsyncIterator
from functools import cache
from typing import Any, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.graph.state import AgentState
from agent.nodes.contextualize import MAX_TURNS, Turn, standalone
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


def describe(node: str, update: dict[str, Any]) -> dict[str, Any]:
    """What a node did, for the UI's step view: decisions and counts, never evidence text."""
    if node == "router" and "plan" in update:
        plan = update["plan"]
        planned = [
            s.search_query
            or (f"{s.metric.company} {s.metric.metric} {', '.join(s.metric.fiscal_years)}"
                if s.metric else f"calculate {s.operation}")
            for s in plan.steps
        ]  # fmt: skip
        return {"route": plan.route, "reason": plan.reason, "plan": planned,
                "tools": [s.tool for s in plan.steps]}  # fmt: skip
    if node == "execute" and "evidence" in update:
        ev = update["evidence"]
        passages = sorted({f"{c['doc']} p.{c['page_start']}" for c in ev.chunks if c.get("doc")})
        figures = []
        for m in ev.metrics:
            what = f"{m.query.company} {m.query.metric}" if m.query else "lookup"
            figures += [f"{what} {v.fiscal_year}: {v.value:,} {v.unit} "
                        f"({v.source.doc} p.{v.source.page})" for v in m.values]  # fmt: skip
            if not m.ok:
                figures.append(f"{what}: {m.error}")
        calcs = [f"{c.label}: {c.result.formula or c.result.value}" if c.result.ok
                 else f"{c.label}: {c.result.error}" for c in ev.calcs]  # fmt: skip
        return {"chunks": len(ev.chunks), "metrics": len(ev.metrics), "calculations": len(ev.calcs),
                "passages": passages, "figures": figures, "calcs": calcs}  # fmt: skip
    if node == "reflection":
        return {"verified": update.get("verified"), "feedback": update.get("feedback", "")}
    return {}


async def stream(
    question: str,
    *,
    session_id: str | None = None,
    user_id: str | None = None,
    tags: list[str] | None = None,
    history: list[Turn] | None = None,
) -> AsyncIterator[tuple[str, Any]]:
    """Run the agent, yielding events as they happen, then ("done", final state):
    ("step", {node, ...}) as each node finishes, ("token", text) as the answer is written,
    ("reset", {attempt}) when a rejected draft is rewritten, ("llm", {model, tokens, ...}) per
    model call, ("tool", {...}) per tool call, ("guard", {pii_masked}) first, ("memory",
    {original, question, changed}) when earlier turns turned a follow-up into a standalone
    question, and ("traced",
    {trace_id}) once the trace is closed. Traced in Langfuse; PII is masked (Presidio) before
    any model or trace sees it."""
    masked = mask_text(question)
    found = sorted(set(re.findall(r"<[A-Z_]+>", masked)) - set(re.findall(r"<[A-Z_]+>", question)))
    yield "guard", {"pii_masked": found, "question": masked}
    question = masked
    # Earlier turns are masked too: they reach the contextualize model and the trace.
    turns = [Turn(question=mask_text(t.question), answer=mask_text(t.answer))
             for t in (history or [])][-MAX_TURNS:]  # fmt: skip
    with trace("ask", question, session_id=session_id, user_id=user_id, tags=tags) as root:
        if turns:
            rewritten = await standalone(question, turns)
            yield "memory", {"original": question, "question": rewritten.question,
                             "changed": rewritten.changed, "turns": len(turns)}  # fmt: skip
            question = rewritten.question
        start: AgentState = {"question": question, "steps": 0, "retries": 0}
        final = start
        modes: Any = ["updates", "values", "custom"]
        async for mode, chunk in build().astream(start, stream_mode=modes):
            if mode == "values":
                final = cast(AgentState, chunk)
            elif mode == "custom":  # from nodes: answer tokens, draft resets, LLM-call details
                kind, payload = next(iter(cast(dict[str, Any], chunk).items()))
                yield kind, payload
            else:
                for node, update in cast(dict[str, Any], chunk).items():
                    yield "step", {"node": node, **describe(node, update or {})}
        reply = final["reply"]
        root.update(
            output=reply.model_dump(),
            metadata={"route": final["plan"].route, "steps": final.get("steps", 0),
                      "retries": final.get("retries", 0), "verified": final.get("verified")},
        )  # fmt: skip
        final["trace_id"] = root.trace_id
    yield "traced", {"trace_id": root.trace_id}
    yield "done", final


async def ask(
    question: str,
    *,
    session_id: str | None = None,
    user_id: str | None = None,
    tags: list[str] | None = None,
    history: list[Turn] | None = None,
) -> AgentState:
    """Run the agent on one question and return its final state (stream() without the steps)."""
    async for kind, payload in stream(question, session_id=session_id, user_id=user_id,
                                      tags=tags, history=history):  # fmt: skip
        if kind == "done":
            return cast(AgentState, payload)
    raise RuntimeError("the agent stream ended without a final state")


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
