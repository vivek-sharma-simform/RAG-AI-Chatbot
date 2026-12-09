"""Step 4b: headline metrics (revenue, profit, EPS...) from each report's profit and loss statement.

Reads table_cells (step 4a) and writes financial_metrics: one row per company, fiscal year,
basis (standalone or consolidated) and metric, with the page it came from. Each report gives
its own year and the prior year, so FY2024 appears twice (FY2024 and FY2025 reports); the
check at the end flags years where the two disagree (restatements or extraction errors).
"""

import argparse
import re
from collections import defaultdict
from typing import Any

import psycopg

from core.settings import get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS financial_metrics (
    company     text NOT NULL,
    fiscal_year text NOT NULL,
    basis       text NOT NULL,          -- standalone | consolidated
    metric      text NOT NULL,
    value       numeric NOT NULL,
    unit        text NOT NULL,          -- crore | million | rupees (EPS)
    doc         text NOT NULL,          -- report the number was read from
    page        int  NOT NULL,
    row_label   text NOT NULL,          -- the label as printed, for audit
    comparative boolean NOT NULL,       -- true: the prior-year column of a later report
    PRIMARY KEY (company, fiscal_year, basis, metric, doc)
);
"""

# metric -> label pattern (matched against the start of the row label, case-insensitive)
METRICS = {
    "revenue_from_operations": r"revenue from operations",
    "other_income": r"other income",
    "total_income": r"total income",
    "employee_benefits_expense": r"employee benefits? expenses?",
    "finance_costs": r"finance costs?",
    "depreciation_amortisation": r"depreciation,? (and )?amorti[sz]ation",
    "total_expenses": r"total expenses",
    "profit_before_tax": r"profit before tax\b",
    "tax_expense": r"(total )?tax expenses?\b",
    "net_profit": r"(net )?profit (for the (year|period)|after tax)\b",
    "eps_basic": r"(basic\b|earnings per (equity )?share.{0,40}basic)",
    "eps_diluted": r"(diluted\b|earnings per (equity )?share.{0,40}diluted)",
}
STATEMENT_ROWS = ("revenue_from_operations", "total_income", "total_expenses",
                  "profit_before_tax", "net_profit")  # fmt: skip
BASES = {"fin_standalone": "standalone", "fin_consolidated": "consolidated"}


def metric_of(label: str) -> str | None:
    if re.search(r"continuing|discontinued", label, re.IGNORECASE):
        return None  # Coforge splits profit and EPS by operations; we want the totals
    for metric, pattern in METRICS.items():
        if re.match(pattern, label.strip(), re.IGNORECASE):
            return metric
    return None


def pick_statement(tables: dict[Any, list[dict[str, Any]]]) -> Any | None:
    """The profit and loss statement: the earliest table holding most of the statement rows."""
    best, best_score = None, 2  # need at least 3 of the 5 statement rows
    for table_id, cells in sorted(tables.items(), key=lambda kv: kv[1][0]["page"]):
        found = {metric_of(c["row_label"]) for c in cells}
        score = sum(m in found for m in STATEMENT_ROWS)
        if score > best_score:
            best, best_score = table_id, score
    return best


def extract_metrics(cells: list[dict[str, Any]], report_fy: str) -> list[dict[str, Any]]:
    """Metrics for the report's year and the prior year, taking the first matching row.

    `cells` must be in reading order: the statement table first, then its continuation.
    EPS takes the last match in its table instead: when EPS is split (continuing,
    discontinued, total), the total comes last.
    """
    prior_fy = f"FY{int(report_fy[2:]) - 1}"
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for c in cells:
        metric = metric_of(c["row_label"])
        if metric is None or c["period"] not in (report_fy, prior_fy) or c["is_percent"]:
            continue
        if re.match(r"\s*as at\b", c["column_label"], re.IGNORECASE):
            continue  # a balance sheet printed side by side with the P&L (Coforge, LTIMindtree)
        label = c["row_label"]
        eps = metric.startswith("eps_")
        if eps and abs(c["value"]) > 5000:
            continue  # "Basic" also labels the weighted-average share count under EPS
        names = [metric]
        if eps and re.search(r"basic and diluted", label, re.IGNORECASE):
            names = ["eps_basic", "eps_diluted"]  # TCS prints one row for both
        for name in names:
            key = (name, c["period"])
            seen = out.get(key)
            if seen is None or (eps and seen["table_id"] == c["table_id"]):
                out[key] = {"metric": name, "fiscal_year": c["period"], "value": c["value"],
                            "unit": "rupees" if eps else c["unit"], "page": c["page"],
                            "row_label": label, "table_id": c["table_id"],
                            "comparative": c["period"] == prior_fy}  # fmt: skip
    return [{k: v for k, v in m.items() if k != "table_id"} for m in out.values()]


def build(conn: psycopg.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT r.doc, r.company, r.fiscal_year AS report_fy, c.section, c.table_id, c.page,"
        " c.row_idx, c.col_idx, c.row_label, c.column_label, c.period, c.value, c.is_percent,"
        " c.unit"
        " FROM table_cells c JOIN report_tables r USING (table_id)"
        " WHERE c.section IN ('fin_standalone', 'fin_consolidated')"
    ).fetchall()
    columns = ["doc", "company", "report_fy", "section", "table_id", "page", "row_idx", "col_idx",
               "row_label", "column_label", "period", "value", "is_percent", "unit"]  # fmt: skip
    grouped: dict[tuple[str, str], dict[Any, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    meta: dict[str, tuple[str, str]] = {}
    for row in rows:
        c = dict(zip(columns, row, strict=True))
        grouped[(c["doc"], c["section"])][c["table_id"]].append(c)
        meta[c["doc"]] = (c["company"], c["report_fy"])

    metrics = []
    for (doc, section), tables in sorted(grouped.items()):
        company, report_fy = meta[doc]
        table_id = pick_statement(tables)
        if table_id is None:
            print(f"  no statement found: {doc} {section}")
            continue
        # The statement often runs onto the next page as a second table (EPS is usually there).
        page = tables[table_id][0]["page"]
        rest = [t for t, cells in tables.items()
                if t != table_id and page <= cells[0]["page"] <= page + 1]  # fmt: skip
        ordered = [
            c
            for t in [table_id, *sorted(rest, key=lambda t: tables[t][0]["page"])]
            for c in sorted(tables[t], key=lambda c: (c["row_idx"], c["col_idx"]))
        ]
        for m in extract_metrics(ordered, report_fy):
            metrics.append({**m, "company": company, "basis": BASES[section], "doc": doc})
    return metrics


def disagreements(metrics: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Pairs where a year's own report and the next report's comparative differ by over 0.1%.

    Mostly real restatements (mergers, stock splits, discontinued operations); the rest
    are extraction errors worth a look.
    """
    by_key: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for m in metrics:
        by_key[(m["company"], m["fiscal_year"], m["basis"], m["metric"])].append(m)
    pairs = []
    for found in by_key.values():
        own = [m for m in found if not m["comparative"]]
        later = [m for m in found if m["comparative"]]
        if own and later:
            a, b = float(own[0]["value"]), float(later[0]["value"])
            if abs(a - b) > 0.5 and abs(a - b) > 0.001 * max(abs(a), abs(b)):  # not rounding
                pairs.append((own[0], later[0]))
    return pairs


def save(conn: psycopg.Connection, metrics: list[dict[str, Any]]) -> None:
    """Replace the whole financial_metrics table in one transaction."""
    conn.execute(SCHEMA)
    with conn.transaction():
        conn.execute("DELETE FROM financial_metrics")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO financial_metrics (company, fiscal_year, basis, metric, value,"
                " unit, doc, page, row_label, comparative) VALUES (%(company)s,"
                " %(fiscal_year)s, %(basis)s, %(metric)s, %(value)s, %(unit)s, %(doc)s,"
                " %(page)s, %(row_label)s, %(comparative)s)",
                metrics,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print, don't write")
    args = parser.parse_args()
    with psycopg.connect(str(get_settings().database_url), autocommit=True) as conn:
        metrics = build(conn)
        pairs = disagreements(metrics)
        print(f"{len(metrics)} metric values; {len(pairs)} differ from the next report:")
        for own, later in sorted(pairs, key=lambda p: (p[0]["company"], p[0]["fiscal_year"])):
            print(f"  {own['company']} {own['fiscal_year']} {own['basis']} {own['metric']}:"
                  f" {own['value']} (p{own['page']}) vs {later['value']}"
                  f" in {later['doc']} (p{later['page']})")  # fmt: skip
        if not args.dry_run:
            save(conn, metrics)


if __name__ == "__main__":
    main()
