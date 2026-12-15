"""Step 4b: picking the P&L statement and reading headline metrics (no database needed)."""

from typing import Any

from ingestion.loaders.financial_metrics import (
    disagreements,
    extract_metrics,
    metric_of,
    pick_statement,
)


def cell(label: str, value: float, period: str = "FY2025", table: str = "pl", row: int = 0,
         column: str = "Year ended March 31, 2025", page: int = 10) -> dict[str, Any]:  # fmt: skip
    return {"table_id": table, "page": page, "row_idx": row, "col_idx": 1, "row_label": label,
            "column_label": column, "period": period, "value": value, "is_percent": False,
            "unit": "crore"}  # fmt: skip


def values(metrics: list[dict[str, Any]]) -> dict[tuple[str, str], float]:
    return {(m["metric"], m["fiscal_year"]): m["value"] for m in metrics}


def test_metric_of_real_labels() -> None:
    assert metric_of("Revenue from Operations") == "revenue_from_operations"
    assert metric_of("Profit before Tax (III-IV)") == "profit_before_tax"
    assert metric_of("Profit after tax (V-VI)") == "net_profit"
    assert metric_of("Depreciation, amortization and impairment expense") == (
        "depreciation_amortisation"
    )
    assert metric_of("Profit before exceptional items and tax") is None
    assert metric_of("Profit for the year from continuing operations") is None
    assert metric_of("Segment revenue") is None


def test_pick_statement_prefers_table_with_most_statement_rows() -> None:
    tables = {
        "segment_note": [cell("Revenue from operations", 1, page=5), cell("Profit before tax", 1)],
        "pl": [cell(label, 1, page=10) for label in
               ("Revenue from operations", "Total income", "Total expenses",
                "Profit before tax", "Profit for the year")],
    }  # fmt: skip
    assert pick_statement(tables) == "pl"
    assert pick_statement({"segment_note": tables["segment_note"]}) is None


def test_extract_metrics_current_and_prior_year_first_match_wins() -> None:
    cells = [
        cell("Revenue from operations", 100, row=0),
        cell("Revenue from operations", 90, period="FY2024", row=0),
        cell("Revenue from operations", 5, row=9),  # a later sub-row must not override
        cell("Revenue from operations", 70, period="FY2023", row=0),  # not this report's years
    ]
    metrics = extract_metrics(cells, "FY2025")
    assert values(metrics) == {("revenue_from_operations", "FY2025"): 100,
                               ("revenue_from_operations", "FY2024"): 90}  # fmt: skip
    assert {m["fiscal_year"]: m["comparative"] for m in metrics} == {"FY2025": False,
                                                                     "FY2024": True}  # fmt: skip


def test_eps_takes_last_row_in_its_table_and_skips_share_counts() -> None:
    cells = [  # Coforge: continuing, discontinued, total; Wipro: share count labelled "Basic"
        cell("Basic earnings per share", 127.16, row=1),
        cell("Basic earnings per share", -4.15, row=2),
        cell("Basic earnings per share", 123.01, row=3),
        cell("Basic", 5_288_285_555, row=4),
        cell("Basic earnings per share", 1.0, table="next_page", row=0),
    ]
    assert values(extract_metrics(cells, "FY2025")) == {("eps_basic", "FY2025"): 123.01}


def test_tcs_basic_and_diluted_row_fills_both() -> None:
    metrics = extract_metrics([cell("Earnings per equity share:- Basic and diluted", 134.19)],
                              "FY2025")  # fmt: skip
    assert values(metrics) == {("eps_basic", "FY2025"): 134.19, ("eps_diluted", "FY2025"): 134.19}


def test_balance_sheet_columns_side_by_side_are_ignored() -> None:
    cells = [
        cell("Revenue from operations", 999, column="As at March 31, 2025"),
        cell("Revenue from operations", 100, column="Year ended March 31, 2025"),
    ]
    assert values(extract_metrics(cells, "FY2025")) == {("revenue_from_operations", "FY2025"): 100}


def test_disagreements_ignore_rounding_flag_restatements() -> None:
    def metric(value: float, comparative: bool, metric: str = "net_profit") -> dict[str, Any]:
        return {"company": "x", "fiscal_year": "FY2024", "basis": "standalone",
                "metric": metric, "value": value, "comparative": comparative}  # fmt: skip

    assert disagreements([metric(26361.58, False), metric(26361, True)]) == []
    restated = disagreements([metric(21286, False, "pat"), metric(20637, True, "pat")])
    assert len(restated) == 1
