"""One way to ask a model for structured output, through LiteLLM, on free tiers.

structured() returns an instance of the Pydantic schema, or None if the model keeps producing
JSON that fails it. It waits out the free tiers' rate limits and dropped connections (up to 10
minutes) instead of failing, so long eval runs survive them.

Each call is one Langfuse generation: model, prompt version, tokens, and the cost the call would
have on the provider's paid tier (LiteLLM's price list), since the free tier costs nothing.
"""

import asyncio
import os
from typing import Any

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # skip a price-list download

import litellm
from langfuse.model import TextPromptClient
from litellm.exceptions import (
    APIConnectionError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
    Timeout,
    UnsupportedParamsError,
)
from pydantic import BaseModel

from core.settings import get_settings
from core.tracing import client

litellm.suppress_debug_info = True  # its retries on rate limits print a banner each time


def api_key(model: str) -> str | None:
    """The key for a LiteLLM model name, e.g. groq/... -> GROQ_API_KEY."""
    key = getattr(get_settings(), f"{model.split('/')[0]}_api_key", None)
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


async def structured[T: BaseModel](
    model: str,
    messages: list[dict[str, str]],
    schema: type[T],
    *,
    name: str = "llm",
    prompt: TextPromptClient | None = None,
    **kwargs: Any,
) -> T | None:
    """The model's reply parsed into `schema`, or None after 3 replies that fail it."""
    bad_json = waits = 0
    with client().start_as_current_observation(
        name=name, as_type="generation", model=model, input=messages, prompt=prompt,
        model_parameters={k: v for k, v in kwargs.items() if isinstance(v, int | float | str)},
    ) as generation:  # fmt: skip
        while bad_json < 3:
            try:
                response = await litellm.acompletion(
                    model=model,
                    api_key=api_key(model),
                    messages=messages,
                    response_format=schema,
                    reasoning_effort="low",
                    **kwargs,
                )
                usage = response.usage
                tokens_in, tokens_out = usage.prompt_tokens, usage.completion_tokens
                price = cost(model, tokens_in, tokens_out)
                generation.update(
                    usage_details={"input": tokens_in, "output": tokens_out},
                    cost_details={"total": price} if price is not None else None,
                    metadata={"rate_limit_waits": waits, "bad_json": bad_json},
                )
                parsed = schema.model_validate_json(response.choices[0].message.content)
                generation.update(output=parsed.model_dump())
                return parsed
            except (RateLimitError, APIConnectionError, InternalServerError, Timeout) as e:
                waits += 1
                if waits > 40:
                    generation.update(level="ERROR", status_message=type(e).__name__)
                    raise RuntimeError("still failing after 10 minutes; run again to resume") from e
                await asyncio.sleep(15)
            except UnsupportedParamsError:  # a config mistake, not bad output: retrying won't help
                generation.update(level="ERROR", status_message="unsupported parameter")
                raise
            except BadRequestError:  # the provider rejected output that fails the schema
                bad_json += 1
            except ValueError:  # JSON that parses but does not match the schema
                bad_json += 1
        generation.update(level="WARNING", status_message="no reply matched the schema",
                          metadata={"rate_limit_waits": waits, "bad_json": bad_json})  # fmt: skip
    return None
