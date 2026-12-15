"""sql_query against the local Postgres: values with sources, restatements, and read-only.

The read-only test creates the table itself, so it runs on CI's empty database. The value
tests check real report figures, so they need the ingested corpus (not in git) and skip
without it.
"""

import asyncio

import psycopg
import pytest

from agent.tools.sql_query import MetricQuery, sql_query
from core.settings import get_settings
from ingestion.loaders.financial_metrics import SCHEMA

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def corpus() -> None:
    """Skip unless the reports have been ingested (TCS's FY2025 metrics are loaded)."""
    with psycopg.connect(str(get_settings().database_url), autocommit=True) as conn:
        conn.execute(SCHEMA)
        sql = "SELECT count(*) FROM financial_metrics WHERE company = 'tcs'"
        row = conn.execute(sql).fetchone()
    if not row or row[0] == 0:
        pytest.skip("needs the ingested corpus: run `uv run python -m ingestion.run` first")


@pytest.mark.usefixtures("corpus")
def test_value_with_source() -> None:
    query = MetricQuery(
        company="tcs", metric="revenue_from_operations", fiscal_years=["FY2025", "FY2030"]
    )
    result = asyncio.run(sql_query(query))
    assert result.ok
    assert result.values[0].value == 255324
    assert result.values[0].unit == "crore"
    assert result.values[0].source.doc == "tcs_annual-report_fy2025"
    assert result.missing_years == ["FY2030"]


@pytest.mark.usefixtures("corpus")
def test_restatement_is_reported() -> None:
    query = MetricQuery(company="wipro", metric="eps_basic", fiscal_years=["FY2024"])
    result = asyncio.run(sql_query(query))
    eps = result.values[0]
    assert (eps.value, eps.restated_value) == (20.89, 10.44)  # bonus issue
    assert eps.restated_source is not None
    assert eps.restated_source.doc == "wipro_annual-report_fy2025"


def test_the_agent_role_cannot_write() -> None:
    with psycopg.connect(str(get_settings().database_url), autocommit=True) as admin:
        admin.execute(SCHEMA)  # CI's database starts empty
    dsn = str(get_settings().database_url_readonly)
    with psycopg.connect(dsn) as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("DELETE FROM financial_metrics")
