"""POST /feedback: a thumbs up or down on an answer, stored as a Langfuse score on its trace.

Thumbs-down traces are the raw material for new golden cases (Phase 10).
"""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from core.tracing import client, enabled
from guardrails.input.pii import mask_text

router = APIRouter(tags=["feedback"])


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trace_id: str = Field(min_length=8, max_length=64, pattern=r"^[0-9a-f]+$")
    value: Literal[1, -1]  # thumbs up / down
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/feedback", status_code=202)
async def feedback(body: Feedback) -> dict[str, str]:
    if not enabled():
        raise HTTPException(503, "Feedback needs tracing (Langfuse), which is off.")
    client().create_score(
        trace_id=body.trace_id,
        name="user_feedback",
        value=body.value,
        data_type="NUMERIC",
        comment=mask_text(body.comment) if body.comment else None,
        score_id=f"{body.trace_id}-user_feedback",  # one vote per answer; a new one replaces it
    )
    return {"status": "recorded"}
