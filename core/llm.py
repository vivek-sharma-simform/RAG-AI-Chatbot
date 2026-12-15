"""One way to ask a model for structured output, through LiteLLM, on free tiers.

structured() returns an instance of the Pydantic schema, or None if the model keeps producing
JSON that fails it. It waits out the free tiers' rate limits and dropped connections (up to 10
minutes) instead of failing, so long eval runs survive them.
"""

import asyncio
import os
from typing import Any

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # skip a price-list download

import litellm
from litellm.exceptions import (
    APIConnectionError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
    Timeout,
)
from pydantic import BaseModel

from core.settings import get_settings

litellm.suppress_debug_info = True  # its retries on rate limits print a banner each time


def api_key(model: str) -> str | None:
    """The key for a LiteLLM model name, e.g. groq/... -> GROQ_API_KEY."""
    key = getattr(get_settings(), f"{model.split('/')[0]}_api_key", None)
    return key.get_secret_value() if key else None


async def structured[T: BaseModel](
    model: str, messages: list[dict[str, str]], schema: type[T], **kwargs: Any
) -> T | None:
    """The model's reply parsed into `schema`, or None after 3 replies that fail it."""
    bad_json = waits = 0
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
            return schema.model_validate_json(response.choices[0].message.content)
        except (RateLimitError, APIConnectionError, InternalServerError, Timeout) as e:
            waits += 1
            if waits > 40:
                raise RuntimeError("still failing after 10 minutes; run again to resume") from e
            await asyncio.sleep(15)
        except BadRequestError:  # the provider rejected output that fails the schema
            bad_json += 1
        except ValueError:  # JSON that parses but does not match the schema
            bad_json += 1
    return None
