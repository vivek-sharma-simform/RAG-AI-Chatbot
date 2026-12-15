"""router: one small-model call that picks the route and plans the tool calls.

Routing and planning share a call to save tokens on the free tier. The plan is then checked in
code: steps with missing fields, calculator inputs that point at anything but an earlier
sql_query step, and steps beyond the budget are dropped before anything runs.
"""

import asyncio
from pathlib import Path

from langfuse import observe

from agent.graph.state import AgentState, Plan, Route, Step
from core.llm import structured
from core.settings import get_settings
from core.tracing import linked_prompt

PROMPT = Path("agent/prompts/router.md").read_text()  # once, not inside the event loop
MAX_PLAN_STEPS = 5


def valid_steps(steps: list[Step], limit: int) -> list[Step]:
    """Keep the steps that can run, renumbering calculator inputs to the kept steps."""
    kept: list[Step] = []
    new_number: dict[int, int] = {}  # the plan's step number -> its number after dropping
    for number, step in enumerate(steps, 1):
        if len(kept) >= limit:
            break
        if step.tool == "vector_search" and not step.search_query:
            continue
        if step.tool == "sql_query" and not step.metric:
            continue
        if step.tool == "calculator":
            inputs = step.inputs or []
            sql_steps = {n for n, s in new_number.items() if kept[s - 1].tool == "sql_query"}
            if not step.operation or not inputs or any(i.step not in sql_steps for i in inputs):
                continue
            step = step.model_copy(
                update={"inputs": [i.model_copy(update={"step": new_number[i.step]})
                                   for i in inputs]}
            )  # fmt: skip
        kept.append(step)
        new_number[number] = len(kept)
    return kept


def route_of(plan: Plan, steps: list[Step]) -> Route:
    """The route follows from the plan: refuse and clarify are the model's call; otherwise one
    lookup is sql or rag, and anything more (a calculation, several lookups) is multi."""
    if plan.route in ("refuse", "clarify"):
        return plan.route
    if len(steps) > 1:
        return "multi"
    return "sql" if steps and steps[0].tool == "sql_query" else "rag"


@observe(name="router", as_type="chain")
async def router(state: AgentState) -> AgentState:
    settings = get_settings()
    version = await asyncio.to_thread(linked_prompt, "router", PROMPT)
    messages = [
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": state["question"]},
    ]
    plan = await structured(settings.router_model, messages, Plan, name="router",
                            prompt=version, temperature=0)  # fmt: skip
    if plan is None:  # the model never produced a valid plan: fall back to a text search
        plan = Plan(reason="no valid plan", route="rag", message="", steps=[])
    limit = min(MAX_PLAN_STEPS, settings.max_agent_steps - 2)  # leave room for the writer
    steps = valid_steps(plan.steps, limit)
    if plan.route not in ("refuse", "clarify") and not steps:
        steps = [Step(tool="vector_search", search_query=state["question"], metric=None,
                      operation=None, inputs=None)]  # fmt: skip
    return {"plan": plan.model_copy(update={"steps": steps, "route": route_of(plan, steps)}),
            "steps": 1}  # fmt: skip
