"""core.llm.structured: config errors must surface instead of looking like bad JSON."""

import asyncio
from types import SimpleNamespace
from typing import Any

import litellm
import pytest
from litellm.exceptions import BadRequestError, UnsupportedParamsError
from pydantic import BaseModel

from core import llm


class Out(BaseModel):
    verdict: str


def reply(content: str) -> Any:
    usage = SimpleNamespace(prompt_tokens=1, completion_tokens=1)
    return SimpleNamespace(
        usage=usage, choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )


def test_unsupported_param_is_raised_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def fake(**_: Any) -> Any:
        nonlocal calls
        calls += 1
        raise UnsupportedParamsError(message="gemini does not support parameters: ['temperature']")

    monkeypatch.setattr(litellm, "acompletion", fake)
    with pytest.raises(UnsupportedParamsError):
        asyncio.run(llm.structured("gemini/x", [], Out, temperature=0))
    assert calls == 1


def test_bad_output_is_retried_then_none(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def fake(**_: Any) -> Any:
        nonlocal calls
        calls += 1
        raise BadRequestError(message="schema", model="x", llm_provider="gemini")

    monkeypatch.setattr(litellm, "acompletion", fake)
    assert asyncio.run(llm.structured("gemini/x", [], Out)) is None
    assert calls == 3


def test_parses_valid_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(**_: Any) -> Any:
        return reply('{"verdict": "pass"}')

    monkeypatch.setattr(litellm, "acompletion", fake)
    assert asyncio.run(llm.structured("gemini/x", [], Out)) == Out(verdict="pass")
