"""sql_query: headline financial metrics from Postgres, as reported and as later restated.

The model never writes SQL. It fills in MetricQuery (company, metric, years, basis) and this
module runs one fixed, parameterised query as the read-only role, so there is nothing to inject
and no table or column to invent. Every value comes back with the document and page it was read
from, for the citation.

Each annual report gives its own year and the year before, so a year can appear twice: as
first reported, and as the prior-year column of the next report. When the two differ (Wipro's
EPS after its bonus issue, Coforge's after its split) the result carries both.
"""

from typing import Literal

import psycopg
from pydantic import BaseModel, Field

from core.settings import get_settings

Company = Literal[
    "tcs", "infosys", "hcltech", "wipro", "techmahindra",
    "ltimindtree", "persistent", "coforge", "mphasis", "ofss",
]  # fmt: skip
Metric = Literal[
    "revenue_from_operations", "other_income", "total_income", "employee_benefits_expense",
    "finance_costs", "depreciation_amortisation", "total_expenses", "profit_before_tax",
    "tax_expense", "net_profit", "eps_basic", "eps_diluted",
]  # fmt: skip

QUERY = """
SELECT fiscal_year, value, unit, doc, page, comparative
FROM financial_metrics
WHERE company = %s AND metric = %s AND basis = %s AND fiscal_year = ANY(%s)
ORDER BY fiscal_year, comparative, doc
"""


class MetricQuery(BaseModel):
    company: Company
    metric: Metric
    fiscal_years: list[str] = Field(min_length=1, max_length=4)
    basis: Literal["consolidated", "standalone"] = "consolidated"


class Source(BaseModel):
    doc: str
    page: int


class MetricValue(BaseModel):
    fiscal_year: str
    value: float  # as first reported, in that year's own report when we have it
    unit: str  # crore, million or rupees (EPS); never converted
    source: Source
    restated_value: float | None = None  # a later report's figure, when it differs
    restated_source: Source | None = None


class MetricResult(BaseModel):
    """Tools never raise into the graph: a failure is ok=False with an error message."""

    ok: bool
    query: MetricQuery | None = None
    values: list[MetricValue] = []
    missing_years: list[str] = []
    error: str | None = None


def differs(a: float, b: float) -> bool:
    return abs(a - b) > 0.005 * max(abs(a), abs(b))


async def sql_query(query: MetricQuery) -> MetricResult:
    """Look up one metric for one company over one or more fiscal years."""
    dsn = str(get_settings().database_url_readonly)
    try:
        async with await psycopg.AsyncConnection.connect(dsn) as conn:
            cursor = await conn.execute(
                QUERY, (query.company, query.metric, query.basis, query.fiscal_years)
            )
            rows = await cursor.fetchall()
    except psycopg.Error as e:
        return MetricResult(ok=False, query=query, error=f"database error: {type(e).__name__}")

    values = []
    for year in sorted(set(query.fiscal_years)):
        reported = [r for r in rows if r[0] == year and not r[5]]
        later = [r for r in rows if r[0] == year and r[5]]
        if not reported and not later:
            continue
        first = (reported or later)[0]
        value = MetricValue(
            fiscal_year=year, value=float(first[1]), unit=first[2],
            source=Source(doc=first[3], page=first[4]),
        )  # fmt: skip
        restated = next((r for r in later if differs(float(r[1]), value.value)), None)
        if reported and restated:
            value.restated_value = float(restated[1])
            value.restated_source = Source(doc=restated[3], page=restated[4])
        values.append(value)
    found = {v.fiscal_year for v in values}
    missing = [y for y in query.fiscal_years if y not in found]
    return MetricResult(ok=bool(values), query=query, values=values, missing_years=missing,
                        error=None if values else "no data for these years")  # fmt: skip
