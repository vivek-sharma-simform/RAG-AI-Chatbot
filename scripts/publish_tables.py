"""Copy the financial tables to a hosted Postgres (Neon) and set up the agent's read-only role.

    uv run python -m scripts.publish_tables

Reads the local admin DSN from settings and the target from NEON_DATABASE_URL (.env). Creates
the table if needed, replaces its rows with the local ones, and creates the role finsight_ro
with a new random password, able only to read (non-negotiable 5). The read-only DSN is written
to .env as NEON_DATABASE_URL_READONLY; nothing secret is printed.
"""

import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from dotenv import dotenv_values, set_key
from psycopg import sql

from core.settings import get_settings
from ingestion.loaders.financial_metrics import SCHEMA

ENV = Path(".env")
COLUMNS = ["company", "fiscal_year", "basis", "metric", "value", "unit", "doc", "page",
           "row_label", "comparative"]  # fmt: skip
COLUMN_LIST = sql.SQL(", ").join(map(sql.Identifier, COLUMNS))
ROLE = "finsight_ro"


def readonly_dsn(admin_dsn: str, password: str) -> str:
    """The admin DSN with the read-only role's name and password instead."""
    parts = urlsplit(admin_dsn)
    host = parts.hostname or ""
    netloc = f"{ROLE}:{password}@{host}" + (f":{parts.port}" if parts.port else "")
    return urlunsplit(parts._replace(netloc=netloc))


def main() -> None:
    target = os.environ.get("NEON_DATABASE_URL") or dotenv_values(ENV).get("NEON_DATABASE_URL")
    if not target:
        raise SystemExit("set NEON_DATABASE_URL in .env first")
    with psycopg.connect(str(get_settings().database_url)) as local:
        query = sql.SQL("SELECT {} FROM financial_metrics").format(COLUMN_LIST)
        rows = local.execute(query).fetchall()
    password = secrets.token_urlsafe(24)
    with psycopg.connect(target) as neon:
        neon.execute(SCHEMA)
        neon.execute("TRUNCATE financial_metrics")
        copy = sql.SQL("COPY financial_metrics ({}) FROM STDIN").format(COLUMN_LIST)
        with neon.cursor().copy(copy) as cp:
            for row in rows:
                cp.write_row(row)
        exists = neon.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [ROLE]).fetchone()
        verb = "ALTER" if exists else "CREATE"
        neon.execute(sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(
            sql.SQL(verb), sql.Identifier(ROLE), sql.Literal(password)))  # fmt: skip
        database = neon.execute("SELECT current_database()").fetchone()[0]  # type: ignore[index]
        for statement in (
            "GRANT CONNECT ON DATABASE {db} TO {role}",
            "GRANT USAGE ON SCHEMA public TO {role}",
            "GRANT SELECT ON ALL TABLES IN SCHEMA public TO {role}",
            "ALTER ROLE {role} SET default_transaction_read_only = on",
        ):
            neon.execute(sql.SQL(statement).format(db=sql.Identifier(database),
                                                   role=sql.Identifier(ROLE)))  # fmt: skip
        copied = neon.execute("SELECT count(*) FROM financial_metrics").fetchone()[0]  # type: ignore[index]
    dsn = readonly_dsn(target, password)
    with psycopg.connect(dsn) as ro:  # prove the role can read and cannot write
        assert ro.execute("SELECT count(*) FROM financial_metrics").fetchone()[0] == copied  # type: ignore[index]
        try:
            ro.execute("DELETE FROM financial_metrics")
            raise SystemExit("the read-only role could write: stopping")
        except psycopg.errors.ReadOnlySqlTransaction:
            pass
    set_key(str(ENV), "NEON_DATABASE_URL_READONLY", dsn, quote_mode="never")
    print(
        f"copied {copied} of {len(rows)} rows; {ROLE} reads and cannot write;"
        " NEON_DATABASE_URL_READONLY saved in .env"
    )


if __name__ == "__main__":
    main()
