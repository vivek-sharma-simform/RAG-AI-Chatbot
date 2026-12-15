"""Langfuse tracing: one trace per question, a span per graph node and tool, a generation per
LLM call with its tokens, cost and prompt version.

Everything is masked before it leaves the process (mask() below), and tracing turns itself off
when no keys are set or LANGFUSE_TRACING=false (as in tests), so the agent never depends on it.

    with trace("ask", question):        # the root span; release, session and tags propagate
        ...                             # @observe'd nodes and llm generations nest inside
"""

import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from typing import Any

from langfuse import Langfuse, LangfuseSpan, propagate_attributes
from langfuse.model import TextPromptClient

from core.settings import get_settings

# Regex masking for now; Presidio replaces it in the input guardrail (Phase 7).
PII = [
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<EMAIL>"),
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "<PAN>"),
    (re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}\b"), "<AADHAAR>"),
    (re.compile(r"(?<![\d.])(?:\+91[ -]?)?[6-9]\d{9}(?!\d|\.\d)"), "<PHONE>"),
]


def mask_text(text: str) -> str:
    for pattern, label in PII:
        text = pattern.sub(label, text)
    return text


def mask(*, data: Any, **_: Any) -> Any:
    """Langfuse's mask hook: applied to every input, output and metadata before export."""
    if isinstance(data, str):
        return mask_text(data)
    if isinstance(data, dict):
        return {k: mask(data=v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [mask(data=v) for v in data]
    return data


@cache
def release() -> str:
    """The code version traces are grouped by: RELEASE in CI, else the git commit (+dirty)."""
    settings = get_settings()
    if settings.release:
        return settings.release
    try:
        command = ["git", "describe", "--always", "--dirty"]
        out = subprocess.run(command, capture_output=True, text=True, timeout=5, check=True)  # noqa: S603 - fixed command
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


@cache
def client() -> Langfuse:
    """The process's Langfuse client; @observe and get_client() find it by its public key."""
    s = get_settings()
    on = s.langfuse_tracing and bool(s.langfuse_public_key and s.langfuse_secret_key)
    return Langfuse(
        public_key=s.langfuse_public_key.get_secret_value() if s.langfuse_public_key else None,
        secret_key=s.langfuse_secret_key.get_secret_value() if s.langfuse_secret_key else None,
        base_url=s.langfuse_host,
        tracing_enabled=on,
        environment=s.environment,
        release=release(),
        mask=mask,
    )


def enabled() -> bool:
    s = get_settings()
    return s.langfuse_tracing and bool(s.langfuse_public_key and s.langfuse_secret_key)


@contextmanager
def trace(
    name: str,
    question: str,
    *,
    session_id: str | None = None,
    user_id: str | None = None,
    tags: list[str] | None = None,
) -> Iterator[LangfuseSpan]:
    """The root span of one request. Release, session, user and tags apply to all inside."""
    lf = client()
    with (
        lf.start_as_current_observation(name=name, as_type="agent", input=question) as root,
        propagate_attributes(
            trace_name=name, session_id=session_id, user_id=user_id, tags=tags, version=release()
        ),  # fmt: skip
    ):
        yield root  # type: ignore[misc]


@cache
def linked_prompt(name: str, text: str) -> TextPromptClient | None:
    """The Langfuse version of a prompt file, created if the file changed since the last one.

    The file in git stays the source of truth (it is what the eval gate tests); Langfuse keeps
    each version and links every generation to the one that produced it.
    """
    if not enabled():
        return None
    lf = client()
    try:
        current = lf.get_prompt(name, label="latest", cache_ttl_seconds=0, max_retries=0,
                                fetch_timeout_seconds=5)  # fmt: skip
        if isinstance(current, TextPromptClient) and current.prompt == text:
            return current
    except Exception:  # not found yet, or Langfuse is down: try creating it
        current = None
    try:
        created = lf.create_prompt(name=name, prompt=text, type="text")  # becomes "latest"
        return created if isinstance(created, TextPromptClient) else None
    except Exception:  # tracing must never break an answer
        return None
