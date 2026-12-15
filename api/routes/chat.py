"""POST /chat: the agent's answer as a Server-Sent Events stream.

Events, as they happen:
    step    {"node": "router", "route": "sql", "reason": ..., "plan": [...]}   one per node
    llm     {"call", "model", "fallback_from", "tokens_in", "tokens_out", "seconds", "usd"}
    guard   {"pii_masked": ["<EMAIL>"], "question"}  first: what the PII gate masked
    tool    {"tool": "vector_search" | "sql_query" | "calculator", ...}   per tool call
    reset   {"attempt"}                         the writer starts a (re)draft
    token   {"text"}                            the next piece of the answer, as it is written
    answer  {"behavior", "answer", "citations", "trace_id", "trace_url", "disclaimer"}  final
    traced  {"trace_id", "url"}                 the Langfuse trace is written
    error   {"detail", "cause"}                 instead of answer: plain reason + the real error
    done    {}

Visitors bring their own provider keys in the X-Groq-Key (required while REQUIRE_USER_KEYS is on,
the default) and X-Gemini-Key (optional fallback) headers. They are used for this request's
model calls only (core.llm.user_keys) and never stored, logged or traced; the server's own keys
are then never used, not even as a fallback.
"""

import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException
from litellm.exceptions import AuthenticationError
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette import EventSourceResponse

from agent.graph.build import stream
from core.llm import ProviderBusyError, QuotaExhaustedError, user_keys
from core.settings import get_settings
from core.tracing import SECRET, client, enabled

router = APIRouter(tags=["chat"])
log = logging.getLogger("api.chat")

DISCLAIMER = (
    "FinSight summarises published annual reports. It is not investment advice; "
    "check the cited pages before relying on a figure."
)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1000)
    session_id: str | None = Field(default=None, max_length=100)


def event(name: str, data: dict[str, Any]) -> dict[str, str]:
    return {"event": name, "data": json.dumps(data, ensure_ascii=False)}


def cause(exc: Exception) -> str:
    """What actually went wrong, for the person asking: the error type, the provider and the
    provider's own message (API keys masked). The stack trace stays in the logs."""
    root = exc.__cause__ or exc
    text = str(root)
    if match := re.search(r'"message":\s*"([^"]+)"', text):  # a provider's JSON error body
        text = match.group(1)
    text = SECRET.sub("<API_KEY>", text.replace("litellm.", "")).strip()
    provider = getattr(root, "llm_provider", None)
    where = f" from {provider}" if provider else ""
    return f"{type(root).__name__}{where}: {text[:300]}"


def failure(exc: Exception) -> str:
    """The reason in plain words, with what the person can do about it."""
    root = exc.__cause__ or exc
    if isinstance(exc, AuthenticationError) or isinstance(root, AuthenticationError):
        return "The model provider rejected your API key. Check the key in the sidebar."
    if isinstance(exc, QuotaExhaustedError):
        return (f"{exc}: your key's free daily quota is used up. Add a Gemini key in the "
                "sidebar as a fallback, or try again tomorrow.")  # fmt: skip
    if isinstance(exc, ProviderBusyError):
        return (f"{exc}: the provider is overloaded or down (free tiers get busy). "
                "Try again in a minute.")  # fmt: skip
    if isinstance(exc, PermissionError):
        return f"{exc}: add that provider's key in the sidebar."
    return "The assistant hit an unexpected error."


async def answer_events(
    body: ChatRequest, keys: dict[str, str | None], *, only: bool = False
) -> AsyncIterator[dict[str, str]]:
    with user_keys(keys, only=only):
        try:
            async for kind, payload in stream(
                body.question, session_id=body.session_id, tags=["api"]
            ):
                if kind == "token":
                    yield event("token", {"text": payload})
                elif kind in ("step", "reset", "llm", "tool", "guard"):
                    yield event(kind, payload)
                elif kind == "traced":
                    yield event("traced", {**payload, "url": trace_url(payload["trace_id"])})
                elif kind == "done":
                    reply, trace_id = payload["reply"], payload.get("trace_id")
                    yield event("answer", {
                        "behavior": reply.behavior,
                        "answer": reply.answer,
                        "citations": [c.model_dump() for c in reply.citations],
                        "trace_id": trace_id,
                        "trace_url": trace_url(trace_id),
                        "verified": payload.get("verified") is not False,
                        "disclaimer": DISCLAIMER,
                    })  # fmt: skip
        except Exception as exc:
            log.exception("chat failed")
            yield event("error", {"detail": failure(exc), "cause": cause(exc)})
    yield event("done", {})


def trace_url(trace_id: str | None) -> str | None:
    """The Langfuse page for this answer's trace, or None when tracing is off."""
    if not (trace_id and enabled()):
        return None
    url = str(client().get_trace_url(trace_id=trace_id))
    settings = get_settings()
    if settings.langfuse_ui_url:  # e.g. the API reaches Langfuse at host.docker.internal
        url = url.replace(settings.langfuse_host.rstrip("/"), settings.langfuse_ui_url.rstrip("/"))
    return url


@router.post("/chat")
async def chat(
    body: ChatRequest,
    x_groq_key: Annotated[str | None, Header(max_length=200)] = None,
    x_gemini_key: Annotated[str | None, Header(max_length=200)] = None,
) -> EventSourceResponse:
    only = get_settings().require_user_keys
    if only and not x_groq_key:
        raise HTTPException(401, "Add your own Groq API key (free at console.groq.com) to ask.")
    keys = {"groq": x_groq_key, "gemini": x_gemini_key}
    return EventSourceResponse(answer_events(body, keys, only=only))
