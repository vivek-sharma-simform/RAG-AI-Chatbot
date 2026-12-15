"""The golden-set checks (they must catch a wrong number, not just pass)."""

import pytest
from pydantic import ValidationError

from evals.golden import GoldenCase, printed


def test_printed_ignores_indian_separators() -> None:
    page = "Revenue from operations 2,55,324 2,40,893\nBasic EPS 134.19 ₹ 48.00"
    assert printed(255324, page)
    assert printed(134.19, page)
    assert printed(48.0, page)
    assert not printed(25532, page)  # part of a bigger number
    assert not printed(55324, page)
    assert not printed(134.1, page)


def test_case_id_pattern() -> None:
    case = {"id": "pos-001", "category": "x", "query": "q", "expected_behavior": "answer",
            "expected_route": "sql"}  # fmt: skip
    GoldenCase.model_validate(case)
    with pytest.raises(ValidationError):
        GoldenCase.model_validate(case | {"id": "case-1"})


def test_number_alternatives_default_empty() -> None:
    from evals.golden import Number

    assert Number(value=1, unit="count").alternatives == []
