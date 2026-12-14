"""Step 4a: turning cleaned table blocks into numbers for Postgres (no database needed)."""

from typing import Any

import pytest

from ingestion.loaders.tables_to_postgres import (
    extract,
    parse_number,
    period_of,
    row_label,
    table_cells,
)

PL_TABLE = """\
| | | Note No. | Year ended - 31 March 2025 | (` crore) Year ended March 31, 2024 |
|---|---|---|---|---|
| I | Revenue from operations | 2.21 | 2,55,324 | 2,40,893 |
| | Other income | | (1,234) | - |
| II | Operating margin | | 24.3% | 24.6% |"""


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("2,55,324", (255324.0, False)),
        ("(1,234)", (-1234.0, False)),
        ("\u22125.2", (-5.2, False)),  # unicode minus sign
        ("13.3%", (13.3, True)),
        ("₹ 30", (30.0, False)),
        ("-", None),
        ("24.6% 6", None),
        ("Note 3", None),
    ],
)
def test_parse_number(cell: str, expected: tuple[float, bool] | None) -> None:
    assert parse_number(cell) == expected


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Year ended March 31, 2025", "FY2025"),
        ("As at - 31 March 2024", "FY2024"),
        ("FY 2024-25", "FY2025"),
        ("FY 24-25", "FY2025"),
        ("FY25", "FY2025"),
        ("Fiscal 2026", "FY2026"),
        ("Particulars", None),
        ("Notes - March 31, 2025 March 31, 2024", None),  # two merged columns
        ("Year ended March 31, 2025 OFSS Stock Plan 2014", "FY2025"),
    ],
)
def test_period_of(header: str, expected: str | None) -> None:
    assert period_of(header) == expected


def test_row_label_skips_enumerators() -> None:
    assert row_label(["I", "Revenue from operations", "2.21"]) == "Revenue from operations"
    assert row_label(["(a)", "Trade  receivables"]) == "Trade receivables"
    assert row_label(["1.", "123"]) is None


def test_table_cells_reads_numbers_skips_note_column() -> None:
    cells = list(table_cells(PL_TABLE))
    revenue = [c for c in cells if c["row_label"] == "Revenue from operations"]
    assert [(c["period"], c["value"]) for c in revenue] == [("FY2025", 255324), ("FY2024", 240893)]
    assert all("Note" not in c["column_label"] for c in cells)  # 2.21 is a note number
    assert [c["value"] for c in cells if c["row_label"] == "Other income"] == [-1234]
    margin = [c for c in cells if c["row_label"] == "Operating margin"]
    assert all(c["is_percent"] for c in margin)


def test_one_year_in_header_dates_every_column() -> None:
    table = "| Year ended March 31, 2025 | BFSI | Total |\n|---|---|---|\n| Revenue | 100 | 250 |"
    assert {c["period"] for c in table_cells(table)} == {"FY2025"}


def block(kind: str, text: str, section: str = "fin_standalone") -> dict[str, Any]:
    return {"doc": "tcs_annual-report_fy2025", "company": "tcs", "fiscal_year": "FY2025",
            "section": section, "page": 7, "kind": kind, "text": text}  # fmt: skip


def test_extract_finds_unit_heading_and_falls_back_to_report_unit() -> None:
    blocks = [
        block("text", "All amounts are in ₹ crore unless stated otherwise."),
        block("heading", "Standalone Statement of Profit and Loss"),
        block("table", "| Item | FY25 |\n|---|---|\n| Revenue | 10 |"),  # unit from the report
        block("text", "(₹ million)", section="mdna"),
        block("table", "| Item | FY25 |\n|---|---|\n| Revenue | 5 |", section="mdna"),
        block("table", "| Item | FY25 |\n|---|---|\n| Visits | 5 |", section="brsr"),
    ]
    tables = list(extract(blocks))
    assert [t["unit"] for t in tables] == ["crore", "million", None]
    assert tables[0]["heading"] == "Standalone Statement of Profit and Loss"
    assert tables[0]["cells"][0]["period"] == "FY2025"
    again = list(extract(blocks))
    assert [t["table_id"] for t in again] == [t["table_id"] for t in tables]  # stable IDs


def test_header_date_leaked_into_first_row_sets_the_period() -> None:
    table = (
        "| | Note | Year ended | (` crore) Year ended |\n|---|---|---|---|\n"
        "| Revenue from operations | 10 | March 31, 2024 202,359 | March 31, 2023 1,90,354 |\n"
        "| Other income | 11 | 7,273 | 5,328 |"
    )
    cells = [(c["row_label"], c["period"], c["value"]) for c in table_cells(table)]
    assert cells == [
        ("Revenue from operations", "FY2024", 202359),
        ("Revenue from operations", "FY2023", 190354),
        ("Other income", "FY2024", 7273),
        ("Other income", "FY2023", 5328),
    ]


def test_merged_notes_and_year_header_is_not_skipped() -> None:
    table = (
        "| | Notes Year ended 31 March 2025 | Year ended 31 March 2024 |\n"
        "|---|---|---|\n| Revenue | 100 | 90 |"
    )
    assert [c["period"] for c in table_cells(table)] == ["FY2025", "FY2024"]
