"""Step 4a: load every table from the cleaned reports into Postgres.

Reads data/interim/<stem>.jsonl and writes two tables:

- report_tables: one row per table (page, heading, unit, the markdown itself).
- table_cells: one row per number in a table, with its row label, column header
  and the fiscal year the column is about, so the agent can answer numbers with SQL.

Values are stored as printed, in the table's unit (crore or million); nothing is converted.
Reloading a report deletes its old rows first, so re-runs never duplicate.
"""

import argparse
import collections
import json
import re
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg

from core.settings import get_settings

INTERIM_DIR = Path("data/interim")
ID_NAMESPACE = uuid.UUID("6d1f3f0e-52a4-4c55-9a0e-1f6b7a3c2d90")

SCHEMA = """
CREATE TABLE IF NOT EXISTS report_tables (
    table_id    uuid PRIMARY KEY,
    doc         text NOT NULL,
    company     text NOT NULL,
    fiscal_year text NOT NULL,
    section     text NOT NULL,
    page        int  NOT NULL,
    heading     text,
    unit        text,
    markdown    text NOT NULL
);
CREATE TABLE IF NOT EXISTS table_cells (
    table_id     uuid NOT NULL REFERENCES report_tables ON DELETE CASCADE,
    row_idx      int  NOT NULL,
    col_idx      int  NOT NULL,
    company      text NOT NULL,
    fiscal_year  text NOT NULL,
    section      text NOT NULL,
    page         int  NOT NULL,
    row_label    text NOT NULL,
    column_label text NOT NULL,
    period       text,
    value        numeric NOT NULL,
    value_text   text NOT NULL,
    is_percent   boolean NOT NULL,
    unit         text,
    PRIMARY KEY (table_id, row_idx, col_idx)
);
CREATE INDEX IF NOT EXISTS report_tables_doc ON report_tables (doc);
CREATE INDEX IF NOT EXISTS table_cells_lookup ON table_cells (company, fiscal_year, section);
"""

UNIT = re.compile(r"\b(crores?|millions?|mn|lakhs?|billions?)\b", re.IGNORECASE)
UNIT_NAMES = {"crore": "crore", "million": "million", "mn": "million", "lakh": "lakh",
              "billion": "billion"}  # fmt: skip
NUMBER = re.compile(r"(?P<neg>[-\u2212\u2013]|\()?\s*(?P<num>\d[\d,]*(\.\d+)?)\s*\)?\s*(?P<pct>%)?")
ENUMERATOR = re.compile(r"[IVX]+\.?|[ivx]{1,4}\.?|\(?[a-zA-Z]\)|\d+[.)]?")  # I, ii, (a), 1.
# Whole header must be "Note"/"Sr. No." etc.: Docling sometimes merges "Notes Year ended 2025".
SKIP_COLUMN = re.compile(r"\s*(notes?|note (- )?no\.?|sr\.? ?no\.?|s\.? ?no\.?|s/n)\s*", re.I)
# A header date that leaked into the first row: "March 31, 2024 202,359".
LEAKED_HEADER = re.compile(
    r"(?P<head>.*\b20\d\d\b.*?)\s+(?P<num>\(?[-\u2212\u2013]?\d[\d,]*(\.\d+)?\)?)"
)
PERIODS = [  # first match wins; each returns the fiscal year the column is about
    (re.compile(r"march 31,?\s*-?\s*(20\d\d)|31(st)? march,?\s*(20\d\d)", re.I), "date"),
    (re.compile(r"\b(20\d\d)\s*-\s*(\d\d)\b"), "range"),  # FY 2024-25, 2024-25
    (re.compile(r"\bFY\s?(\d\d)\s*-\s*(\d\d)\b", re.I), "short_range"),  # FY 24-25
    (re.compile(r"\b(FY|fiscal)\s?(20)?(\d\d)\b", re.I), "fy"),  # FY2025, FY 25, Fiscal 2025
]


def parse_number(cell: str) -> tuple[float, bool] | None:
    """'2,55,324' -> 255324; '(1,234)' -> -1234; '13.3%' -> (13.3, True). Else None."""
    text = cell.replace("₹", "").replace("`", "").strip()
    match = NUMBER.fullmatch(text)
    if not match:
        return None
    value = float(match["num"].replace(",", ""))
    return (-value if match["neg"] else value), bool(match["pct"])


def period_of(header: str) -> str | None:
    """The fiscal year a column is about: 'Year ended March 31, 2025' -> 'FY2025'.

    A header with two different dates (Docling merged two columns) can't be dated: None.
    """
    dates = {m[0] or m[2] for m in PERIODS[0][0].findall(header)}
    if len(dates) > 1:
        return None
    for pattern, kind in PERIODS:
        match = pattern.search(header)
        if not match:
            continue
        if kind == "date":
            return f"FY{match[1] or match[3]}"
        if kind in ("range", "short_range"):
            return f"FY20{match[2]}"
        return f"FY20{match[3]}"
    return None


def split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def row_label(cells: list[str]) -> str | None:
    """First cell with words in it, skipping enumerators like 'I', '(a)' or '1.'."""
    for cell in cells:
        if re.search(r"[A-Za-z]{2}", cell) and not ENUMERATOR.fullmatch(cell):
            return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f]", " ", cell)).strip()
    return None


def unit_of(text: str) -> str | None:
    match = UNIT.search(text)
    return UNIT_NAMES[match[1].lower().rstrip("s")] if match else None


def report_unit(blocks: list[dict[str, Any]]) -> str | None:
    """The unit the financial statements use: the one mentioned most in fin_* sections."""
    counts = collections.Counter(
        UNIT_NAMES[m.lower().rstrip("s")]
        for b in blocks
        if b["section"].startswith("fin_")
        for m in UNIT.findall(b["text"][:300] if b["kind"] == "table" else b["text"])
    )
    return counts.most_common(1)[0][0] if counts else None


def table_cells(markdown: str) -> Iterator[dict[str, Any]]:
    """Yield one dict per number: row and column position, labels, period, value."""
    lines = [line for line in markdown.splitlines() if line.strip().startswith("|")]
    if len(lines) < 3:
        return
    header = split_row(lines[0])
    # A header naming one year ("Year ended March 31, 2025 | BFSI | ...") dates every column.
    header_periods = {p for p in map(period_of, header) if p}
    table_period = header_periods.pop() if len(header_periods) == 1 else None
    leaked: dict[int, str] = {}  # column -> period found in a leaked header cell
    for row_idx, line in enumerate(lines[2:]):
        cells = split_row(line)
        label = row_label(cells)
        if label is None:
            continue
        for col_idx, cell in enumerate(cells):
            column = header[col_idx] if col_idx < len(header) else ""
            if SKIP_COLUMN.fullmatch(column):
                continue
            number = parse_number(cell)
            match = LEAKED_HEADER.fullmatch(cell) if number is None else None
            if match and period_of(match["head"]):
                leaked[col_idx] = period_of(match["head"]) or ""
                cell = match["num"]
                number = parse_number(cell)
            if number is None:
                continue
            period = leaked.get(col_idx) or period_of(column) or table_period
            yield {"row_idx": row_idx, "col_idx": col_idx, "row_label": label,
                   "column_label": column, "period": period,
                   "value": number[0], "value_text": cell, "is_percent": number[1]}  # fmt: skip


def extract(blocks: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """One dict per table, with its unit, heading and parsed cells."""
    default_unit = report_unit(blocks)
    heading = ""
    recent = ""  # short text just before the table, often "(₹ crore)"
    for index, block in enumerate(blocks):
        if block["kind"] == "heading":
            heading, recent = block["text"], ""
            continue
        if block["kind"] != "table":
            if len(block["text"]) < 80:
                recent = block["text"]
            continue
        markdown = block["text"]
        first_line = markdown.splitlines()[0] if markdown else ""
        unit = unit_of(first_line) or unit_of(heading) or unit_of(recent)
        if unit is None and block["section"].startswith("fin_"):
            unit = default_unit
        cells = list(table_cells(markdown))
        yield {
            "table_id": uuid.uuid5(ID_NAMESPACE, f"{block['doc']}|{index}|{markdown}"),
            "doc": block["doc"], "company": block["company"],
            "fiscal_year": block["fiscal_year"], "section": block["section"],
            "page": block["page"], "heading": heading or None, "unit": unit,
            "markdown": markdown, "cells": cells,
        }  # fmt: skip
        recent = ""


def load_file(conn: psycopg.Connection, in_file: Path, force: bool = False) -> None:
    """Replace one report's tables in a single transaction. Needs an autocommit connection."""
    doc = in_file.stem
    exists = conn.execute("SELECT 1 FROM report_tables WHERE doc = %s LIMIT 1", (doc,)).fetchone()
    if exists and not force:
        print(f"skip {doc} (already loaded; --force to reload)", flush=True)
        return
    blocks = [json.loads(line) for line in in_file.open(encoding="utf-8")]
    tables = list(extract(blocks))
    with conn.transaction():
        conn.execute("DELETE FROM report_tables WHERE doc = %s", (doc,))
        with conn.cursor() as cur:
            with cur.copy(
                "COPY report_tables (table_id, doc, company, fiscal_year, section, page,"
                " heading, unit, markdown) FROM STDIN"
            ) as copy:
                for t in tables:
                    copy.write_row([t["table_id"], t["doc"], t["company"], t["fiscal_year"],
                                    t["section"], t["page"], t["heading"], t["unit"],
                                    t["markdown"]])  # fmt: skip
            with cur.copy(
                "COPY table_cells (table_id, row_idx, col_idx, company, fiscal_year, section,"
                " page, row_label, column_label, period, value, value_text, is_percent, unit)"
                " FROM STDIN"
            ) as copy:
                for t in tables:
                    for c in t["cells"]:
                        copy.write_row([t["table_id"], c["row_idx"], c["col_idx"], t["company"],
                                        t["fiscal_year"], t["section"], t["page"],
                                        c["row_label"], c["column_label"], c["period"],
                                        c["value"], c["value_text"], c["is_percent"],
                                        None if c["is_percent"] else t["unit"]])  # fmt: skip
    n_cells = sum(len(t["cells"]) for t in tables)
    no_unit = sum(t["unit"] is None for t in tables if t["section"].startswith("fin_"))
    print(f"{doc}: {len(tables)} tables, {n_cells} numbers, "
          f"financial tables without a unit: {no_unit}", flush=True)  # fmt: skip


def find_cleaned(in_dir: Path, company: str | None, fy: str | None) -> list[Path]:
    files = sorted(in_dir.glob("*.jsonl"))
    if company:
        files = [f for f in files if f.stem.startswith(f"{company.lower()}_")]
    if fy:
        files = [f for f in files if f.stem.endswith(f"_{fy.lower()}")]
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--company", help="only this company, e.g. tcs")
    parser.add_argument("--fy", help="only this fiscal year, e.g. fy2025")
    parser.add_argument("--force", action="store_true", help="reload reports already loaded")
    parser.add_argument("--in-dir", type=Path, default=INTERIM_DIR)
    args = parser.parse_args()

    files = find_cleaned(args.in_dir, args.company, args.fy)
    if not files:
        raise SystemExit(f"No cleaned reports in {args.in_dir}; run step 2 first.")
    # autocommit: each report is its own transaction (see load_file), not one for the whole run
    with psycopg.connect(str(get_settings().database_url), autocommit=True) as conn:
        conn.execute(SCHEMA)
        for in_file in files:
            load_file(conn, in_file, force=args.force)


if __name__ == "__main__":
    main()
