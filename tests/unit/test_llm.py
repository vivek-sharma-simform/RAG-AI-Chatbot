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


def test_user_keys_override_the_servers_for_one_block() -> None:
    groq, gemini = llm.api_key("groq/openai/gpt-oss-20b"), llm.api_key("gemini/x")
    with llm.user_keys({"groq": "gsk_user", "gemini": None}):
        assert llm.api_key("groq/openai/gpt-oss-20b") == "gsk_user"
        assert llm.api_key("gemini/x") == gemini  # no key given: the server's
    assert llm.api_key("groq/openai/gpt-oss-20b") == groq  # back to the server's after
    with llm.user_keys({"groq": "gsk_user"}, only=True):
        assert llm.api_key("gemini/x") is None  # the server's key is never used


def test_api_keys_never_reach_traces() -> None:
    from core.tracing import mask

    text = "AuthenticationError: invalid key gsk_abcdefghijklmnopqrstuvwxyz123456"
    assert mask(data=text) == "AuthenticationError: invalid key <API_KEY>"


@pytest.fixture
def chain(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Groq first, Gemini as the fallback, keys for both, and no real sleeping."""
    from pydantic import SecretStr

    from core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "groq_api_key", SecretStr("gsk_test"))
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("gemini_test"))
    monkeypatch.setattr(settings, "llm_fallbacks", ["gemini/flash"])
    monkeypatch.setattr(llm, "RETRY_SECONDS", 0)
    return []


def test_provider_outage_falls_back_to_the_next_provider(
    monkeypatch: pytest.MonkeyPatch, chain: list[str]
) -> None:
    from litellm.exceptions import APIConnectionError

    async def fake(**kw: Any) -> Any:
        chain.append(kw["model"])
        if kw["model"].startswith("groq/"):
            raise APIConnectionError(message="down", llm_provider="groq", model=kw["model"])
        return reply('{"verdict": "pass"}')

    monkeypatch.setattr(litellm, "acompletion", fake)
    assert asyncio.run(llm.structured("groq/x", [], Out)) == Out(verdict="pass")
    assert chain == ["groq/x", "groq/x", "gemini/flash"]  # two tries, then the fallback


def test_rate_limit_falls_back_at_once(monkeypatch: pytest.MonkeyPatch, chain: list[str]) -> None:
    from litellm.exceptions import RateLimitError

    async def fake(**kw: Any) -> Any:
        chain.append(kw["model"])
        if kw["model"].startswith("groq/"):
            raise RateLimitError(message="daily cap", llm_provider="groq", model=kw["model"])
        return reply('{"verdict": "pass"}')

    monkeypatch.setattr(litellm, "acompletion", fake)
    assert asyncio.run(llm.structured("groq/x", [], Out)) == Out(verdict="pass")
    assert chain == ["groq/x", "gemini/flash"]  # no waiting on a daily cap


def test_no_key_at_all_fails_instead_of_reading_the_environment(
    monkeypatch: pytest.MonkeyPatch, chain: list[str]
) -> None:
    async def fake(**kw: Any) -> Any:
        chain.append(kw["model"])
        return reply('{"verdict": "pass"}')

    monkeypatch.setattr(litellm, "acompletion", fake)
    with llm.user_keys({}, only=True), pytest.raises(PermissionError):
        asyncio.run(llm.structured("groq/x", [], Out))
    assert chain == []  # no call was made with somebody else's key


def test_a_daily_cap_with_no_fallback_fails_at_once(
    monkeypatch: pytest.MonkeyPatch, chain: list[str]
) -> None:
    from litellm.exceptions import RateLimitError

    async def fake(**kw: Any) -> Any:
        chain.append(kw["model"])
        raise RateLimitError(message="Limit 100, Used 100: requests per day (RPD)",
                             llm_provider="groq", model=kw["model"])  # fmt: skip

    monkeypatch.setattr(litellm, "acompletion", fake)
    from core.settings import get_settings

    monkeypatch.setattr(get_settings(), "llm_fallbacks", [])
    with pytest.raises(llm.QuotaExhaustedError):
        asyncio.run(llm.structured("groq/x", [], Out))
    assert chain == ["groq/x"]  # one call, no 10-minute wait


def test_overload_503_is_retried_not_fatal(
    monkeypatch: pytest.MonkeyPatch, chain: list[str]
) -> None:
    from litellm.exceptions import ServiceUnavailableError

    async def fake(**kw: Any) -> Any:
        chain.append(kw["model"])
        if len(chain) == 1:
            raise ServiceUnavailableError(message="high demand", llm_provider="gemini",
                                          model=kw["model"])  # fmt: skip
        return reply('{"verdict": "pass"}')

    monkeypatch.setattr(litellm, "acompletion", fake)
    from core.settings import get_settings

    monkeypatch.setattr(get_settings(), "llm_fallbacks", [])
    assert asyncio.run(llm.structured("gemini/x", [], Out)) == Out(verdict="pass")
    assert chain == ["gemini/x", "gemini/x"]


def test_a_visitor_waits_about_a_minute_not_ten(
    monkeypatch: pytest.MonkeyPatch, chain: list[str]
) -> None:
    from litellm.exceptions import ServiceUnavailableError

    async def fake(**kw: Any) -> Any:
        chain.append(kw["model"])
        raise ServiceUnavailableError(message="high demand", llm_provider="gemini",
                                      model=kw["model"])  # fmt: skip

    monkeypatch.setattr(litellm, "acompletion", fake)
    from core.settings import get_settings

    monkeypatch.setattr(get_settings(), "llm_fallbacks", [])
    with llm.user_keys({"gemini": "k"}, only=True), pytest.raises(llm.ProviderBusyError):
        asyncio.run(llm.structured("gemini/x", [], Out))
    assert len(chain) == 7  # the first try and 6 quick retries (45 s at most), not 40


def test_a_visitor_gets_quick_backoff_while_evals_keep_the_patient_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from litellm.exceptions import ServiceUnavailableError
    from pydantic import SecretStr

    from core.settings import get_settings

    slept: list[float] = []

    async def no_sleep(seconds: float) -> None:
        slept.append(seconds)

    calls = 0

    async def flaky(**kw: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise ServiceUnavailableError(message="busy", llm_provider="gemini", model="x")
        return reply('{"verdict": "pass"}')

    monkeypatch.setattr(litellm, "acompletion", flaky)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    monkeypatch.setattr(get_settings(), "llm_fallbacks", [])
    with llm.user_keys({"gemini": "k"}, only=True):
        asyncio.run(llm.structured("gemini/x", [], Out))
    assert slept == [1, 2, 4]  # a person waits 7 s, not 45
    slept.clear()
    calls = 0
    monkeypatch.setattr(get_settings(), "gemini_api_key", SecretStr("k"))
    asyncio.run(llm.structured("gemini/x", [], Out))
    assert slept == [15, 15, 15]  # evals: unchanged
