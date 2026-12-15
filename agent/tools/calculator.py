"""calculator: the arithmetic the agent needs (growth, CAGR, ratios, differences), in code.

Non-negotiable #1: numbers come from SQL or this calculator, never from the model. The model
picks the operation and passes the values it got from sql_query; nothing is evaluated as text.
"""

from typing import Literal

from pydantic import BaseModel, Field

Operation = Literal["growth_pct", "cagr_pct", "ratio_pct", "difference", "sum"]


class Calculation(BaseModel):
    operation: Operation
    values: list[float] = Field(min_length=1, max_length=10)  # in time order where it matters
    years: int | None = None  # cagr_pct from [first, last]: the years between them


class CalculationResult(BaseModel):
    ok: bool
    value: float | None = None
    formula: str = ""  # shown to the user, so the working is visible
    error: str | None = None


def calculate(calc: Calculation) -> CalculationResult:
    """growth_pct [old, new]; cagr_pct [first, last] with `years`, or one value per year;
    ratio_pct [part, whole]; difference [old, new]; sum [a, b, ...]."""
    v, op = calc.values, calc.operation
    if op in ("growth_pct", "ratio_pct", "difference") and len(v) != 2:
        return CalculationResult(ok=False, error=f"{op} needs exactly two values")
    years = calc.years if calc.years and len(v) == 2 else len(v) - 1
    if op == "cagr_pct" and years < 1:
        return CalculationResult(ok=False, error="cagr_pct needs two years or more")
    if (op in ("growth_pct", "cagr_pct") and v[0] <= 0) or (op == "ratio_pct" and v[1] == 0):
        return CalculationResult(ok=False, error=f"{op} is undefined for these values")

    if op == "growth_pct":
        value, formula = (v[1] - v[0]) / v[0] * 100, f"({v[1]:g} - {v[0]:g}) / {v[0]:g} x 100"
    elif op == "cagr_pct":
        value = ((v[-1] / v[0]) ** (1 / years) - 1) * 100
        formula = f"({v[-1]:g} / {v[0]:g})^(1/{years}) - 1"
    elif op == "ratio_pct":
        value, formula = v[0] / v[1] * 100, f"{v[0]:g} / {v[1]:g} x 100"
    elif op == "difference":
        value, formula = v[1] - v[0], f"{v[1]:g} - {v[0]:g}"
    else:
        value, formula = sum(v), " + ".join(f"{x:g}" for x in v)
    return CalculationResult(ok=True, value=round(value, 2), formula=formula)
