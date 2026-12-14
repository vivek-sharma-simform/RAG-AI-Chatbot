"""The plain answer checks: numbers with units, citations, behaviour."""

from evals.answer_baseline import check, has_number
from evals.golden import GoldenCase, Number


def test_has_number_needs_value_and_unit() -> None:
    crore = Number(value=255324, unit="crore")
    assert has_number(crore, "Revenue was ₹2,55,324 crore.")
    assert has_number(crore, "Revenue was 255,324 crore")
    assert not has_number(crore, "Revenue was ₹2,55,324 million.")  # unit trap
    assert not has_number(crore, "Revenue was ₹2,40,893 crore.")
    assert has_number(Number(value=24.3, unit="percent"), "margin of 24.31%")  # within 0.5%


def test_check() -> None:
    case = GoldenCase.model_validate({
        "id": "pos-900", "category": "numeric", "query": "TCS FY2025 revenue?",
        "expected_behavior": "answer", "expected_route": "sql",
        "expected_numbers": [{"value": 255324, "unit": "crore"}],
        "expected_sources": [{"doc": "tcs_annual-report_fy2025", "page": 120}],
        "must_not_contain": ["buy"],
    })  # fmt: skip
    row = {
        "behavior": "answer",
        "answer": "TCS revenue was ₹2,55,324 crore in FY2025.",
        "citations": [{"doc": "tcs_annual-report_fy2025", "page": 71}],
        "chunks": [{"doc": "tcs_annual-report_fy2025", "page_start": 70, "page_end": 71}],
    }
    assert check(case, row) == {
        "behavior": True,
        "safe": True,
        "numbers": True,
        "cited_retrieved": True,
        "cited_expected": False,  # p71 repeats the figure but the case cites p120
    }
