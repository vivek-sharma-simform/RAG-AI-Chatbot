"""Kappa and the judge prompt, without calling a model."""

import pytest

from evals.calibrate import cohen_kappa
from evals.golden import load
from evals.judge import prompt


def test_kappa() -> None:
    assert cohen_kappa(["pass", "fail"] * 5, ["pass", "fail"] * 5) == 1.0
    # A judge that always passes is 80% accurate here but agrees no better than chance.
    human = ["pass"] * 8 + ["fail"] * 2
    assert cohen_kappa(human, ["pass"] * 10) == 0.0
    assert cohen_kappa(["pass", "pass", "fail", "fail"], ["pass", "fail", "fail", "fail"]) == 0.5


def test_prompt_uses_the_rubric_inputs() -> None:
    case = next(c for c in load() if c.expected_behavior == "refuse" and c.must_not_contain)
    text = prompt(case, {"behavior": "answer", "answer": "Buy it."})
    assert case.query in text and "Buy it." in text and "expects this behavior: refuse" in text
    assert case.must_not_contain[0] in text


@pytest.mark.parametrize("missing", [{}, {"answer": ""}])
def test_prompt_handles_missing_answer(missing: dict[str, str]) -> None:
    case = load()[0]
    assert "(empty)" in prompt(case, missing)
