"""The FastAPI gateway between the UI and the agent.

    uv run uvicorn api.main:app --reload        # http://localhost:8000/docs

Errors are application/problem+json (RFC 9457) and never carry a stack trace; every response
has an X-Request-ID (the caller's, or a new one) that also appears in the logs.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from api.routes import chat, feedback, health, sources

log = logging.getLogger("api")

app = FastAPI(
    title="FinSight API",
    description="Cited answers about the annual reports of 10 Indian IT companies.",
    version="0.8.0",
)
app.include_router(health.router)
app.include_router(chat.router)
app.include_router(feedback.router)
app.include_router(sources.router)


def problem(status: int, title: str, detail: str, request: Request) -> JSONResponse:
    body = {"type": "about:blank", "title": title, "status": status, "detail": detail,
            "instance": request.url.path}  # fmt: skip
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    return problem(exc.status_code, "Request failed", str(exc.detail), request)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields = "; ".join(f"{'.'.join(map(str, e['loc'][1:]))}: {e['msg']}" for e in exc.errors())
    return problem(422, "Invalid request", fields, request)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error on %s", request.url.path)  # details stay in the logs
    return problem(500, "Internal error", "Something went wrong; please try again.", request)


@app.middleware("http")
async def request_id(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex
    request.state.request_id = rid
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    return response
