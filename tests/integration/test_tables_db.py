"""Step 4a against the local Postgres: reloads never duplicate, the agent's role can read."""

import json
from pathlib import Path

import psycopg
import pytest

from core.settings import get_settings
from ingestion.loaders.tables_to_postgres import SCHEMA, load_file

pytestmark = pytest.mark.integration
DOC = "zz-test_annual-report_fy2025"


def test_reload_is_idempotent_and_readable(tmp_path: Path) -> None:
    table = "| Item | FY25 | FY24 |\n|---|---|---|\n| Revenue | 10 | 9 |"
    row = {"doc": DOC, "company": "zz-test", "fiscal_year": "FY2025", "section": "fin_standalone",
           "page": 3, "kind": "table", "text": table}  # fmt: skip
    in_file = tmp_path / f"{DOC}.jsonl"
    in_file.write_text(json.dumps(row) + "\n")

    with psycopg.connect(str(get_settings().database_url), autocommit=True) as conn:
        conn.execute(SCHEMA)
        try:
            load_file(conn, in_file, force=True)
            load_file(conn, in_file, force=True)
            count = conn.execute(
                "SELECT count(*) FROM table_cells WHERE company = 'zz-test'"
            ).fetchone()
            assert count == (2,)
            with psycopg.connect(str(get_settings().database_url_readonly)) as ro:
                values = ro.execute(
                    "SELECT period, value FROM table_cells"
                    " WHERE company = 'zz-test' ORDER BY period"
                ).fetchall()
            assert [(p, float(v)) for p, v in values] == [("FY2024", 9.0), ("FY2025", 10.0)]
        finally:
            conn.execute("DELETE FROM report_tables WHERE doc = %s", (DOC,))
