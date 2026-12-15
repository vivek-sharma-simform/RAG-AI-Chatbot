"""contextualize: turn a follow-up ("And in FY2024?") into a standalone question.

Runs before the graph, and only when the conversation has earlier turns, so a first question
costs no extra call and the evals (no history) are unchanged. It resolves references only; the
rest of the pipeline then works on the standalone question as usual.
"""

import asyncio
from pathlib import Path

from langfuse import observe
from pydantic import BaseModel, Field

from core.llm import structured
from core.settings import get_settings
from core.tracing import linked_prompt

PROMPT = Path("agent/prompts/contextualize.md").read_text()  # once, not inside the event loop
MAX_TURNS = 3  # question/answer pairs kept: enough for follow-ups, cheap in tokens
MAX_ANSWER_CHARS = 600  # earlier answers only resolve references; their gist is enough


class Turn(BaseModel):
    question: str = Field(max_length=1000)
    answer: str = Field(default="", max_length=4000)


class Standalone(BaseModel):
    question: str
    changed: bool


def render(history: list[Turn]) -> str:
    lines = []
    for turn in history[-MAX_TURNS:]:
        lines.append(f"User: {turn.question}")
        if turn.answer:
            lines.append(f"Assistant: {turn.answer[:MAX_ANSWER_CHARS]}")
    return "\n".join(lines)


@observe(name="contextualize", as_type="chain")
async def standalone(question: str, history: list[Turn]) -> Standalone:
    """The question rewritten to stand alone, or unchanged if it already does (or on failure)."""
    if not history:
        return Standalone(question=question, changed=False)
    version = await asyncio.to_thread(linked_prompt, "contextualize", PROMPT)
    messages = [{"role": "system", "content": PROMPT.format(history=render(history))},
                {"role": "user", "content": question}]  # fmt: skip
    result = await structured(get_settings().router_model, messages, Standalone,
                              name="contextualize", prompt=version, temperature=0)  # fmt: skip
    if result is None or not result.question.strip():
        return Standalone(question=question, changed=False)
    return result
