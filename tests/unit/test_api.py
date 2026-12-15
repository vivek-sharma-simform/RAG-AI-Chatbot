"""The API with the agent faked: SSE event order, user keys, errors as problem+json."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent.graph.state import Citation, Reply
from api.main import app
from api.routes import chat
from core.llm import ProviderBusyError, api_key
from core.settings import get_settings

client = TestClient(app)
KEY = {"X-Groq-Key": "gsk_visitor"}


def events(text: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse an SSE body into (event, data) pairs."""
    out = []
    for block in text.replace("\r\n", "\n").strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            out.append((fields["event"], json.loads(fields.get("data", "{}"))))
    return out


async def fake_stream(question: str, **_: Any) -> AsyncIterator[tuple[str, Any]]:
    yield "step", {"node": "router", "route": "sql", "key_used": api_key("groq/x")}
    yield "step", {"node": "writer"}
    reply = Reply(behavior="answer", answer="₹2,55,324 crore",
                  citations=[Citation(doc="tcs_annual-report_fy2025", page=182)])  # fmt: skip
    yield "done", {"reply": reply, "trace_id": "abc123def456"}


def test_health() -> None:
    response = client.get("/health")
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"]


def test_chat_streams_steps_then_the_cited_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat, "stream", fake_stream)
    response = client.post("/chat", json={"question": "TCS revenue FY2025?"},
                           headers={"X-Groq-Key": "gsk_visitor"})  # fmt: skip
    got = events(response.text)
    assert [name for name, _ in got] == ["step", "step", "answer", "done"]
    assert got[0][1]["key_used"] == "gsk_visitor"  # the visitor's key reached the model call
    answer = got[2][1]
    assert answer["answer"] == "₹2,55,324 crore"
    assert answer["citations"] == [{"doc": "tcs_annual-report_fy2025", "page": 182}]
    assert answer["trace_id"] == "abc123def456"
    assert "not investment advice" in answer["disclaimer"]


def test_chat_failure_is_an_error_event_without_internals(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(question: str, **_: Any) -> AsyncIterator[tuple[str, Any]]:
        yield "step", {"node": "router"}
        raise ValueError("secret internal detail")

    monkeypatch.setattr(chat, "stream", broken)
    got = events(client.post("/chat", json={"question": "x"}, headers=KEY).text)
    assert [name for name, _ in got] == ["step", "error", "done"]
    assert got[1][1]["detail"] == "The assistant hit an unexpected error."
    assert got[1][1]["cause"] == "ValueError: secret internal detail"  # the real reason, shown


def test_overloaded_providers_are_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    async def exhausted(question: str, **_: Any) -> AsyncIterator[tuple[str, Any]]:
        raise ProviderBusyError("gemini/x still failing after 4 retries")
        yield  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(chat, "stream", exhausted)
    got = events(client.post("/chat", json={"question": "x"}, headers=KEY).text)
    assert "try again in a minute" in got[0][1]["detail"].lower()
    assert got[0][1]["cause"].startswith("ProviderBusyError")


def test_a_visitor_key_is_required() -> None:
    response = client.post("/chat", json={"question": "x"})
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert "Groq API key" in response.json()["detail"]


def test_the_servers_keys_are_never_used_for_visitors(monkeypatch: pytest.MonkeyPatch) -> None:
    async def keys_seen(question: str, **_: Any) -> AsyncIterator[tuple[str, Any]]:
        yield "step", {"node": "router", "groq": api_key("groq/x"), "gemini": api_key("gemini/y")}

    monkeypatch.setattr(chat, "stream", keys_seen)
    got = events(client.post("/chat", json={"question": "x"}, headers=KEY).text)
    assert got[0][1] == {"node": "router", "groq": "gsk_visitor", "gemini": None}


def test_local_mode_answers_with_the_servers_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "require_user_keys", False)
    monkeypatch.setattr(chat, "stream", fake_stream)
    assert client.post("/chat", json={"question": "x"}).status_code == 200


def test_invalid_request_is_problem_json() -> None:
    response = client.post("/chat", json={"question": "", "extra": 1})
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert "question" in response.json()["detail"]


def test_feedback_needs_tracing() -> None:
    response = client.post("/feedback", json={"trace_id": "abc123def456", "value": 1})
    assert response.status_code == 503  # tracing is off in tests
    bad = client.post("/feedback", json={"trace_id": "abc123def456", "value": 5})
    assert bad.status_code == 422


def test_sources_serve_only_manifest_reports() -> None:
    assert client.get("/sources/..%2F..%2F.env.pdf").status_code == 404
    assert client.get("/sources/not_a_report.pdf").status_code == 404


def test_sources_serve_a_listed_report() -> None:
    response = client.get("/sources/tcs_annual-report_fy2025.pdf")
    if response.status_code == 404:
        pytest.skip("reports not downloaded (data/raw is not in git)")
    assert response.headers["content-type"] == "application/pdf"


def test_daily_quota_tells_the_visitor_what_to_do(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.llm import QuotaExhaustedError

    async def capped(question: str, **_: Any) -> AsyncIterator[tuple[str, Any]]:
        raise QuotaExhaustedError("daily quota used up for groq/x")
        yield  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(chat, "stream", capped)
    got = events(client.post("/chat", json={"question": "x"}, headers=KEY).text)
    assert "Gemini key" in got[0][1]["detail"]


def test_the_answer_streams_token_by_token(monkeypatch: pytest.MonkeyPatch) -> None:
    async def typing(question: str, **_: Any) -> AsyncIterator[tuple[str, Any]]:
        yield "reset", {"attempt": 1}
        for piece in ["₹2,55,", "324 ", "crore"]:
            yield "token", piece
        yield "llm", {"call": "writer", "model": "groq/x", "fallback_from": None}
        async for item in fake_stream(question):
            if item[0] == "done":
                yield item

    monkeypatch.setattr(chat, "stream", typing)
    got = events(client.post("/chat", json={"question": "x"}, headers=KEY).text)
    assert [n for n, _ in got] == ["reset", "token", "token", "token", "llm", "answer", "done"]
    assert "".join(d["text"] for n, d in got if n == "token") == "₹2,55,324 crore"
    assert got[5][1]["trace_url"] is None  # tracing is off in tests


def test_provider_errors_show_the_providers_own_message() -> None:
    from litellm.exceptions import ServiceUnavailableError

    err = ServiceUnavailableError(
        message='GeminiException - {"error": {"code": 503, "message": "This model is '
        'currently experiencing high demand.", "key": "AIzaSyA1234567890abcdefghijklmnopqrstuv"}}',
        llm_provider="gemini",
        model="gemini/x",
    )
    assert chat.cause(err) == (
        "ServiceUnavailableError from gemini: This model is currently experiencing high demand."
    )


def test_trace_links_point_where_a_browser_can_open_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.settings import get_settings

    class FakeClient:
        def get_trace_url(self, trace_id: str) -> str:
            return f"http://host.docker.internal:3000/project/p/traces/{trace_id}"

    monkeypatch.setattr(chat, "enabled", lambda: True)
    monkeypatch.setattr(chat, "client", lambda: FakeClient())
    monkeypatch.setattr(get_settings(), "langfuse_host", "http://host.docker.internal:3000")
    monkeypatch.setattr(get_settings(), "langfuse_ui_url", "http://localhost:3000")
    assert asyncio.run(chat.trace_url("abc")) == "http://localhost:3000/project/p/traces/abc"


def test_earlier_turns_reach_the_agent_so_follow_ups_work(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def remembering(question: str, **kw: Any) -> AsyncIterator[tuple[str, Any]]:
        seen.update(kw)
        yield "memory", {"original": question, "question": "TCS revenue FY2024?",
                         "changed": True, "turns": 1}  # fmt: skip
        async for item in fake_stream(question):
            if item[0] == "done":
                yield item

    monkeypatch.setattr(chat, "stream", remembering)
    body = {
        "question": "And in FY2024?",
        "history": [{"question": "TCS revenue FY2025?", "answer": "₹2,55,324 crore"}],
    }
    got = events(client.post("/chat", json=body, headers=KEY).text)
    assert [t.question for t in seen["history"]] == ["TCS revenue FY2025?"]
    assert got[0] == ("memory", {"original": "And in FY2024?", "question": "TCS revenue FY2024?",
                                 "changed": True, "turns": 1})  # fmt: skip


def test_history_is_bounded() -> None:
    turns = [{"question": f"q{n}", "answer": "a"} for n in range(4)]
    response = client.post("/chat", json={"question": "x", "history": turns}, headers=KEY)
    assert response.status_code == 422  # at most 3 earlier turns


def test_langfuse_failing_never_breaks_an_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    class Rejecting:
        def get_trace_url(self, trace_id: str) -> str:
            raise RuntimeError("UnauthorizedError: invalid credentials")

    monkeypatch.setattr(chat, "enabled", lambda: True)
    monkeypatch.setattr(chat, "client", lambda: Rejecting())
    monkeypatch.setattr(chat, "stream", fake_stream)
    got = events(client.post("/chat", json={"question": "x"}, headers=KEY).text)
    answer = dict(got)["answer"]
    assert answer["answer"] == "₹2,55,324 crore" and answer["trace_url"] is None
