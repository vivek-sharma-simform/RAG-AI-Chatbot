"""The calculator: the only place the agent does arithmetic."""

import pytest

from agent.tools.calculator import Calculation, calculate


@pytest.mark.parametrize(
    ("operation", "values", "expected"),
    [
        ("growth_pct", [117055, 130144], 11.18),  # HCLTech FY2026 revenue growth
        ("ratio_pct", [145788, 255324], 57.1),  # TCS employee costs / revenue
        ("difference", [117055, 130144], 13089),
        ("cagr_pct", [100, 110, 121], 10.0),
        ("sum", [1, 2, 3.5], 6.5),
    ],
)
def test_operations(operation: str, values: list[float], expected: float) -> None:
    result = calculate(Calculation.model_validate({"operation": operation, "values": values}))
    assert result.ok
    assert result.value == pytest.approx(expected, abs=0.01)
    assert result.formula


@pytest.mark.parametrize(
    ("operation", "values"),
    [("growth_pct", [5]), ("growth_pct", [0, 5]), ("ratio_pct", [5, 0]), ("cagr_pct", [5])],
)
def test_bad_input_is_an_error_not_an_exception(operation: str, values: list[float]) -> None:
    result = calculate(Calculation.model_validate({"operation": operation, "values": values}))
    assert not result.ok
    assert result.error


def test_cagr_from_first_and_last_with_years() -> None:
    result = calculate(Calculation(operation="cagr_pct", values=[100, 121], years=2))
    assert result.value == 10.0
