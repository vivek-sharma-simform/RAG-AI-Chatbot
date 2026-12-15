"""One way to ask a model for structured output, through LiteLLM, on free tiers.

structured() returns an instance of the Pydantic schema, or None if the model keeps producing
JSON that fails it. It waits out the free tiers' rate limits and dropped connections (up to 10
minutes) instead of failing, so long eval runs survive them.

Each call is one Langfuse generation: model, prompt version, tokens, and the cost the call would
have on the provider's paid tier (LiteLLM's price list), since the free tier costs nothing.
"""

import asyncio
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import Any

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # skip a price-list download

import litellm
from langfuse.model import TextPromptClient
from langgraph.config import get_stream_writer
from litellm.exceptions import (
    APIConnectionError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
    ServiceUnavailableError,
    Timeout,
    UnsupportedParamsError,
)
from pydantic import BaseModel

from core.settings import get_settings
from core.tracing import client

RETRY_SECONDS = 15  # between retries on the last model in the chain (evals, scripts)
# When a person is waiting (an API request with their own keys): back off quickly instead,
# 1 + 2 + 4 + 8 + 15 + 15 = 45 s at most, then explain the failure.
INTERACTIVE_BACKOFF = (1, 2, 4, 8, 15, 15)
litellm.suppress_debug_info = True  # its retries on rate limits print a banner each time


# Worth retrying, or falling back on: rate limits, outages, overload (503) and timeouts.
TRANSIENT = (RateLimitError, APIConnectionError, InternalServerError, ServiceUnavailableError,
             Timeout)  # fmt: skip


class ProviderBusyError(RuntimeError):
    """Every model in the chain kept failing with transient errors (overloaded or down)."""


class QuotaExhaustedError(RuntimeError):
    """A provider's daily cap is reached and nothing is left in the fallback chain: waiting
    minutes would not help, so fail at once."""


# Keys a user brought for this request ("bring your own key"), by provider: {"groq": "gsk_..."}.
# A ContextVar, so concurrent requests never see each other's keys; never stored or logged.
# With only=True the server's own keys are never used inside the block, not even for fallbacks.
_user_keys: ContextVar[tuple[dict[str, str], bool] | None] = ContextVar("user_keys", default=None)


@contextmanager
def user_keys(keys: dict[str, str | None], *, only: bool = False) -> Iterator[None]:
    """Use these provider keys for every LLM call made inside the block (this request only).
    only=True: providers without a user key get no key at all (the call is skipped)."""
    own = {provider: key for provider, key in keys.items() if key}
    token = _user_keys.set((own, only))
    try:
        yield
    finally:
        _user_keys.reset(token)


def api_key(model: str) -> str | None:
    """The key for a LiteLLM model name: the user's own for this request if they gave one,
    else the server's (groq/... -> GROQ_API_KEY), unless the user's keys must be used only."""
    provider = model.split("/")[0]
    if (context := _user_keys.get()) is not None:
        own, only = context
        if provider in own:
            return own[provider]
        if only:
            return None
    key = getattr(get_settings(), f"{provider}_api_key", None)
    return key.get_secret_value() if key else None


def cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """USD at the paid tier's prices, or None for a model LiteLLM has no price for. Priced from
    our model name: the response names the model without its provider prefix (groq/)."""
    try:
        prices = litellm.cost_per_token(
            model=model, prompt_tokens=input_tokens, completion_tokens=output_tokens
        )
        return float(sum(prices))
    except Exception:  # a missing price must not fail the call
        return None


def emit(event: dict[str, Any]) -> None:
    """Send an event to the LangGraph stream (stream_mode "custom"); a no-op outside a graph."""
    with suppress(RuntimeError):  # not inside a running graph (CLI, evals, tests)
        get_stream_writer()(event)


def partial_string(text: str, field: str) -> str:
    """The value of a JSON string field so far, from a reply still being streamed."""
    match = re.search(rf'"{field}"\s*:\s*"', text)
    if not match:
        return ""
    out, i, escapes = [], match.end(), {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/"}
    while i < len(text):
        char = text[i]
        if char == '"':
            break
        if char == "\\":
            if i + 1 >= len(text):
                break  # an escape cut off mid-stream: wait for the next chunk
            nxt = text[i + 1]
            if nxt == "u":
                if i + 6 > len(text):
                    break
                out.append(chr(int(text[i + 2 : i + 6], 16)))
                i += 6
                continue
            out.append(escapes.get(nxt, nxt))
            i += 2
            continue
        out.append(char)
        i += 1
    return "".join(out)


async def _complete(
    model: str,
    messages: list[dict[str, str]],
    schema: type[BaseModel],
    on_text: Callable[[str], None] | None,
    kwargs: dict[str, Any],
) -> tuple[str, int, int]:
    """One call: (content, input tokens, output tokens), streaming the answer if asked."""
    common: dict[str, Any] = {
        "model": model, "api_key": api_key(model), "messages": messages,
        "response_format": schema, "reasoning_effort": "low",
        "drop_params": True,  # e.g. Gemini 3 takes no temperature: drop, don't fail
        **kwargs,
    }  # fmt: skip
    if on_text is None:
        response = await litellm.acompletion(**common)
        usage = response.usage
        return response.choices[0].message.content, usage.prompt_tokens, usage.completion_tokens
    stream = await litellm.acompletion(**common, stream=True,
                                       stream_options={"include_usage": True})  # fmt: skip
    chunks, text, sent = [], "", ""
    async for chunk in stream:
        chunks.append(chunk)
        if chunk.choices and (delta := chunk.choices[0].delta.content):
            text += delta
            answer = partial_string(text, "answer")
            if len(answer) > len(sent):
                on_text(answer[len(sent) :])
                sent = answer
    full = litellm.stream_chunk_builder(chunks, messages=messages)
    usage = getattr(full, "usage", None)
    return text, getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0)


async def structured[T: BaseModel](
    model: str,
    messages: list[dict[str, str]],
    schema: type[T],
    *,
    name: str = "llm",
    prompt: TextPromptClient | None = None,
    on_text: Callable[[str], None] | None = None,
    **kwargs: Any,
) -> T | None:
    """The model's reply parsed into `schema`, or None after 3 replies that fail it.

    With on_text, the reply is streamed and on_text gets each new piece of its "answer" field
    as it arrives (the rest of the JSON is parsed at the end); a provider that cannot stream
    with a schema is retried without streaming.

    Falls back along settings.llm_fallbacks (e.g. Groq -> Gemini): at once on a rate limit
    (a free tier's daily cap won't clear in seconds), after two tries on an outage. The last
    model in the chain waits and retries for up to 10 minutes instead.
    """
    bad_json = waits = tries_here = 0
    streaming = on_text is not None
    chain = [m for m in get_settings().llm_fallbacks if m != model and api_key(m)]
    if api_key(model) is None and _user_keys.get() is not None:
        if not chain:  # never let LiteLLM fall back to a key from the environment
            raise PermissionError(f"no API key for {model.split('/')[0]}")
        model = chain.pop(0)
    current = model
    with client().start_as_current_observation(
        name=name, as_type="generation", model=model, input=messages, prompt=prompt,
        model_parameters={k: v for k, v in kwargs.items() if isinstance(v, int | float | str)},
    ) as generation:  # fmt: skip
        while bad_json < 3:
            try:
                started = time.monotonic()
                content, tokens_in, tokens_out = await _complete(
                    current, messages, schema, on_text if streaming else None, kwargs
                )
                price = cost(current, tokens_in, tokens_out)
                generation.update(
                    model=current,
                    usage_details={"input": tokens_in, "output": tokens_out},
                    cost_details={"total": price} if price is not None else None,
                    metadata={"rate_limit_waits": waits, "bad_json": bad_json,
                              "fallback_from": model if current != model else None},
                )  # fmt: skip
                emit({"llm": {"call": name, "model": current,
                              "fallback_from": model if current != model else None,
                              "tokens_in": tokens_in, "tokens_out": tokens_out,
                              "seconds": round(time.monotonic() - started, 2),
                              "usd": price, "retries": waits, "bad_json": bad_json}})  # fmt: skip
                parsed = schema.model_validate_json(content)
                generation.update(output=parsed.model_dump())
                return parsed
            except TRANSIENT as e:
                tries_here += 1
                if chain and (isinstance(e, RateLimitError) or tries_here >= 2):
                    current, tries_here = chain.pop(0), 0  # this provider is out: the next one
                    continue
                if isinstance(e, RateLimitError) and "per day" in str(e):
                    generation.update(level="ERROR", status_message="daily quota used up")
                    raise QuotaExhaustedError(f"daily quota used up for {current}") from e
                waits += 1
                # a person is waiting on an API request (user keys set): give up after ~1 minute
                interactive = _user_keys.get() is not None
                if waits > (len(INTERACTIVE_BACKOFF) if interactive else 40):
                    generation.update(level="ERROR", status_message=type(e).__name__)
                    raise ProviderBusyError(
                        f"{current} still failing after {waits - 1} retries"
                    ) from e
                delay = INTERACTIVE_BACKOFF[waits - 1] if interactive else RETRY_SECONDS
                await asyncio.sleep(min(delay, RETRY_SECONDS))
            except UnsupportedParamsError:  # a config mistake, not bad output: retrying won't help
                generation.update(level="ERROR", status_message="unsupported parameter")
                raise
            except BadRequestError:  # the provider rejected output that fails the schema
                bad_json += 1
                streaming = False  # or it can't stream with a schema: the next try won't
            except ValueError:  # JSON that parses but does not match the schema
                bad_json += 1
        generation.update(level="WARNING", status_message="no reply matched the schema",
                          metadata={"rate_limit_waits": waits, "bad_json": bad_json})  # fmt: skip
    return None
