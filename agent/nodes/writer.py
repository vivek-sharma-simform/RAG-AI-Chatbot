"""writer: the one large-model call that turns the evidence into a cited answer.

refuse and clarify routes skip the tools and the writer: respond() returns the router's
message as the reply.
"""

import asyncio
from pathlib import Path

from langfuse import observe

from agent.graph.state import AgentState, Evidence, Reply
from core.llm import emit, structured
from core.settings import get_settings
from core.tracing import linked_prompt

PROMPT = Path("agent/prompts/writer.md").read_text()  # once, not inside the event loop


def indian(value: float) -> str:
    """Indian digit grouping, as the reports print it: 2,55,324 and 1,234.56."""
    whole, _, fraction = f"{abs(value):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = ",".join(([head] if head else []) + groups + [tail])
    text += "" if fraction == "00" else "." + fraction
    return ("-" if value < 0 else "") + text


def money(value: float, unit: str) -> str:
    """Amounts as the reports print them: ₹ with the unit word, EPS per share. Million
    amounts also show their crore equivalent, for comparing with companies that use crore."""
    if unit == "rupees":
        return f"₹{indian(value)} per share"
    if unit == "million":
        return f"₹{indian(value)} million (= ₹{indian(round(value / 10, 2))} crore)"
    return f"₹{indian(value)} {unit}"


def contexts(evidence: Evidence) -> list[dict[str, object]]:
    """Every piece of evidence as a passage with its source: excerpts, figures, calculations."""
    out: list[dict[str, object]] = [
        {"doc": c["doc"], "page_start": c["page_start"], "page_end": c["page_end"],
         "text": c["text"], "kind": "excerpt"}
        for c in evidence.chunks
    ]  # fmt: skip
    for m in evidence.metrics:
        if not m.query:
            continue
        q = m.query
        for v in m.values:
            text = f"{q.company} {q.metric} {v.fiscal_year} ({q.basis}): {money(v.value, v.unit)}"
            if v.restated_value is not None and v.restated_source:
                src = v.restated_source
                text += (f" as first reported; RESTATED to {money(v.restated_value, v.unit)} in "
                         f"[{src.doc} p.{src.page}]. Give both figures.")  # fmt: skip
            out.append({"doc": v.source.doc, "page_start": v.source.page,
                        "page_end": v.source.page, "text": text, "kind": "figure"})  # fmt: skip
        if m.missing_years:
            out.append({"doc": "", "page_start": 0, "page_end": 0, "kind": "figure",
                        "text": f"{q.company} {q.metric}: no data for "
                                f"{', '.join(m.missing_years)}"})  # fmt: skip
    for c in evidence.calcs:
        r = c.result
        text = (f"{c.operation} of {c.label} = {r.value} ({r.formula})" if r.ok
                else f"{c.operation} of {c.label}: not possible, {r.error}")  # fmt: skip
        out.append({"doc": "", "page_start": 0, "page_end": 0, "text": text, "kind": "calc"})
    return out


def render(evidence: Evidence) -> str:
    sections = {"excerpt": "EXCERPTS", "figure": "FIGURES", "calc": "CALCULATIONS"}
    parts = []
    for kind, title in sections.items():
        items = [c for c in contexts(evidence) if c["kind"] == kind]
        if not items:
            continue
        lines = [f"[{c['doc']} p.{c['page_start']}] {c['text']}" if c["doc"] else str(c["text"])
                 for c in items]  # fmt: skip
        note = " (no source of their own: cite the figures they use)" if kind == "calc" else ""
        parts.append(title + note + "\n" + "\n\n".join(lines))
    return "\n\n".join(parts) or "(nothing found)"


@observe(name="writer", as_type="chain")
async def writer(state: AgentState) -> AgentState:
    version = await asyncio.to_thread(linked_prompt, "writer", PROMPT)
    feedback = state.get("feedback", "")
    note = f"\nYour previous draft was rejected: {feedback} Fix this.\n" if feedback else ""
    prompt = PROMPT.format(evidence=render(state["evidence"]), feedback=note)
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": state["question"]}]  # fmt: skip
    # Stream the answer as it is written; a retry after reflection starts the draft afresh.
    emit({"reset": {"attempt": state.get("retries", 0) + 1}})
    reply = await structured(get_settings().generator_model, messages, Reply, name="writer",
                             prompt=version, on_text=lambda t: emit({"token": t}),
                             temperature=0)  # fmt: skip
    if reply is None:
        answer = "Sorry, I could not put together an answer. Please try again."
        reply = Reply(behavior="abstain", answer=answer, citations=[])
    return {"reply": reply, "steps": state.get("steps", 0) + 1}


@observe(name="respond", as_type="chain")
async def respond(state: AgentState) -> AgentState:
    plan = state["plan"]
    behavior = "refuse" if plan.route == "refuse" else "clarify"
    default = "I can't help with that." if behavior == "refuse" else "Could you say more?"
    reply = Reply(behavior=behavior, answer=plan.message or default, citations=[])
    return {"reply": reply, "verified": True}
