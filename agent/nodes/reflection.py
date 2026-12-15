"""reflection: check the draft against the evidence, in code, before it reaches the user.

- Every number in the answer must appear in the evidence (a SQL figure, a calculation or an
  excerpt) within rounding (0.5%). Years and small counts ("3 years", "1:1") are ignored.
- Every citation must point at evidence that was retrieved: an excerpt's page range, or the
  page a figure (or its restatement) was read from.
- An answer must cite something.

Citations that name no report (the writer sometimes cites "CALCULATIONS") are dropped in code
when real ones remain: repairing is cheaper than another model call. A failed check sends the
draft back to the writer with the reason, at most MAX_RETRIES times and within the step budget;
after that the last draft is returned, marked unverified.
"""

import re

from langfuse import observe

from agent.graph.state import AgentState, Evidence, Reply
from agent.nodes.writer import contexts
from core.settings import get_settings

MAX_RETRIES = 2
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def numbers(text: str) -> list[float]:
    return [float(x) for x in NUMBER.findall(re.sub(r"(?<=\d),(?=\d)", "", text))]


def checkable(x: float, raw_has_point: bool) -> bool:
    """Numbers worth checking: decimals, and integers of 3+ digits that are not years."""
    if raw_has_point:
        return True
    return x >= 100 and not 1990 <= x <= 2035


def sources(evidence: Evidence) -> list[tuple[str, int, int]]:
    out = [(c["doc"], c["page_start"], c["page_end"]) for c in evidence.chunks]
    for m in evidence.metrics:
        for v in m.values:
            out.append((v.source.doc, v.source.page, v.source.page))
            if v.restated_source:
                out.append((v.restated_source.doc, v.restated_source.page,
                            v.restated_source.page))  # fmt: skip
    return out


def problems(reply: Reply, evidence: Evidence) -> list[str]:
    if reply.behavior in ("refuse", "clarify", "abstain"):
        return []
    found = [x for c in contexts(evidence) for x in numbers(str(c["text"]))]
    found += [c.result.value for c in evidence.calcs if c.result.value is not None]
    out = []
    raw = re.findall(r"\d[\d,]*(?:\.\d+)?", reply.answer)
    for token in raw:
        x = float(token.replace(",", ""))
        if checkable(x, "." in token) and not any(
            abs(x - y) <= 0.005 * max(abs(y), 1e-9) for y in found
        ):
            out.append(f"{token} is not in the evidence")
    known = sources(evidence)
    for c in reply.citations:
        if c.page is None or not any(c.doc == d and a <= c.page <= b for d, a, b in known):
            out.append(f"[{c.doc} p.{c.page}] is not one of the sources")
    if not reply.citations:
        out.append("the answer cites nothing")
    return out


def drop_non_documents(reply: Reply) -> Reply:
    """Remove citations that name no report (e.g. "CALCULATIONS" or "FIGURES").

    An answer keeps them when no real one remains, so the retry feedback can name them; an
    abstention, refusal or question is never checked against sources, so it loses them always
    (a link to "FIGURES.pdf" helps nobody).
    """
    real = [c for c in reply.citations if "_annual-report_" in c.doc and c.page is not None]
    keep = real or reply.behavior != "answer"
    return reply.model_copy(update={"citations": real}) if keep else reply


@observe(name="reflection", as_type="evaluator")
async def reflection(state: AgentState) -> AgentState:
    reply = drop_non_documents(state["reply"])
    found = problems(reply, state["evidence"])
    if not found:
        return {"reply": reply, "verified": True, "feedback": ""}
    return {
        "reply": reply,
        "verified": False,
        "feedback": "; ".join(found) + ". Use only numbers and sources from the evidence.",
        "retries": state.get("retries", 0) + 1,
    }


def retry_or_end(state: AgentState) -> str:
    out_of_budget = state.get("steps", 0) >= get_settings().max_agent_steps
    if state.get("verified") or state.get("retries", 0) > MAX_RETRIES or out_of_budget:
        return "end"
    return "writer"
