"""Liveness (the process is up) and readiness (its databases answer)."""

import asyncio

import psycopg
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from core.settings import get_settings
from ingestion.loaders.chunks_to_qdrant import COLLECTION, connect

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def check_qdrant() -> bool:
    return connect().collection_exists(COLLECTION)


async def check_postgres() -> bool:
    dsn = str(get_settings().database_url_readonly)
    async with await psycopg.AsyncConnection.connect(dsn, connect_timeout=3) as conn:
        await conn.execute("SELECT 1 FROM financial_metrics LIMIT 1")
    return True


@router.get("/ready")
async def ready() -> JSONResponse:
    checks: dict[str, bool] = {}
    probes = {"qdrant": asyncio.to_thread(check_qdrant), "postgres": check_postgres()}
    for name, probe in probes.items():
        try:
            checks[name] = bool(await asyncio.wait_for(probe, timeout=5))
        except Exception:  # any failure means not ready
            checks[name] = False
    ok = all(checks.values())
    return JSONResponse({"status": "ready" if ok else "not ready", **checks},
                        status_code=200 if ok else 503)  # fmt: skip
