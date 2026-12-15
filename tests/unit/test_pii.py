"""Presidio PII masking: identifiers are masked, report figures and executives' names are not."""

import pytest

from guardrails.input.pii import mask_text

AADHAAR = "2345 6789 0124"  # passes the Verhoeff checksum


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("My email is test.user@example.com, TCS revenue?", "My email is <EMAIL>, TCS revenue?"),
        ("Call +91 98765 43210 about Infosys", "Call <PHONE> about Infosys"),
        ("or 9876543210, thanks", "or <PHONE>, thanks"),
        (f"Aadhaar {AADHAAR}", "Aadhaar <AADHAAR>"),
        ("my PAN is ABCDE1234F", "my PAN is <PAN>"),
        ("card 4111 1111 1111 1111", "card <CARD>"),
        ("from 10.0.0.1", "from <IP>"),
    ],
)
def test_identifiers_are_masked(text: str, masked: str) -> None:
    assert mask_text(text) == masked


@pytest.mark.parametrize(
    "text",
    [
        "Revenue was ₹2,55,324 crore, up from ₹2,40,893 crore; EPS ₹64.50.",
        "Persistent: ₹1,47,484.49 million in FY2026, 98,215.87 million in FY2024, 33,497 staff.",
        "What did Salil Parekh say about AI in FY2025?",
        "Compare HCLTech and Infosys basic EPS (₹64.16 vs ₹64.50) on page 102.",
        "1234 5678 9012 fails the Aadhaar checksum",
        "",
    ],
)
def test_figures_names_and_non_pii_are_kept(text: str) -> None:
    assert mask_text(text) == text
