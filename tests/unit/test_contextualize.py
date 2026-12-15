"""Follow-ups ("And in FY2024?") become standalone questions; first questions cost nothing."""

import asyncio
from typing import Any

import pytest

from agent.nodes import contextualize
from agent.nodes.contextualize import Standalone, Turn, render, standalone

TCS = Turn(question="What was TCS's revenue in FY2025?", answer="₹2,55,324 crore [tcs p.182]")


def test_no_history_means_no_model_call(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_: Any, **__: Any) -> None:
        raise AssertionError("no model call without history")

    monkeypatch.setattr(contextualize, "structured", boom)
    assert asyncio.run(standalone("Infosys risks?", [])) == Standalone(
        question="Infosys risks?", changed=False
    )


def test_a_follow_up_is_rewritten_with_the_conversation(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []

    async def model(_: str, messages: list[dict[str, str]], schema: Any, **__: Any) -> Any:
        sent.extend(messages)
        return schema(question="What was TCS's revenue in FY2024?", changed=True)

    monkeypatch.setattr(contextualize, "structured", model)
    got = asyncio.run(standalone("And in FY2024?", [TCS]))
    assert got == Standalone(question="What was TCS's revenue in FY2024?", changed=True)
    assert "User: What was TCS's revenue in FY2025?" in sent[0]["content"]
    assert sent[1] == {"role": "user", "content": "And in FY2024?"}


def test_a_failed_rewrite_falls_back_to_the_question_as_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def nothing(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(contextualize, "structured", nothing)
    assert asyncio.run(standalone("And in FY2024?", [TCS])).question == "And in FY2024?"


def test_only_the_last_turns_go_in_and_long_answers_are_trimmed() -> None:
    turns = [Turn(question=f"q{n}", answer="x" * 3000) for n in range(5)]
    text = render(turns)
    assert "User: q0" not in text and "User: q4" in text  # the last 3 turns
    assert max(len(line) for line in text.splitlines()) <= len("Assistant: ") + 600
