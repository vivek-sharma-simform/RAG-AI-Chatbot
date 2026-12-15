"""Tracing masks PII before export and stays off in tests."""

from core.tracing import enabled, linked_prompt, mask
from guardrails.input.pii import mask_text


def test_pii_is_masked() -> None:
    text = "Mail a.b@example.co.in, PAN ABCDE1234F, call +91 9876543210, Aadhaar 2345 6789 0124."
    assert mask_text(text) == "Mail <EMAIL>, PAN <PAN>, call <PHONE>, Aadhaar <AADHAAR>."


def test_report_figures_are_not_masked() -> None:
    text = "Revenue ₹2,55,324 crore (₹8,97,603 million), FY2025, attrition 13.3%, 6,07,979 staff."
    assert mask_text(text) == text


def test_mask_walks_nested_data() -> None:
    data = {"q": "x@y.com", "steps": [{"query": "PAN ABCDE1234F"}], "n": 3}
    assert mask(data=data) == {"q": "<EMAIL>", "steps": [{"query": "PAN <PAN>"}], "n": 3}


def test_tracing_is_off_in_tests() -> None:
    assert not enabled()
    assert linked_prompt("router", "text") is None


def test_cost_uses_paid_tier_prices() -> None:
    from core.llm import cost

    assert cost("groq/openai/gpt-oss-120b", 1_000_000, 1_000_000) == 0.75  # $0.15 in + $0.60 out
    assert cost("no-such/model", 10, 10) is None
