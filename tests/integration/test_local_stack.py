"""Smoke tests against `docker compose -f infra/docker/docker-compose.yml up -d`."""

import psycopg
import pytest
from qdrant_client import QdrantClient

from core.settings import get_settings

pytestmark = pytest.mark.integration


def test_qdrant_is_reachable() -> None:
    client = QdrantClient(url=get_settings().qdrant_url, timeout=5)
    client.get_collections()


def test_postgres_is_reachable() -> None:
    with psycopg.connect(str(get_settings().database_url), connect_timeout=5) as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_readonly_role_cannot_write() -> None:
    """Non-negotiable 5: the agent's DB user is read-only."""
    dsn = str(get_settings().database_url_readonly)
    with (
        psycopg.connect(dsn, connect_timeout=5) as conn,
        pytest.raises(psycopg.errors.ReadOnlySqlTransaction),
    ):
        conn.execute("CREATE TABLE should_fail (id int)")
