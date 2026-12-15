"""The answer judge: one LLM call grades a reply against the golden case, pass or fail.

The judge is settings.judge_model (Gemini), a different family from the generator (gpt-oss),
so it does not share the generator's blind spots. It writes its reasoning before the verdict,
and the rubric depends on the case's expected behavior (evals/prompts/judge.md). Verdicts are
cached in .cache/judge by the exact prompt, so re-scoring costs nothing.

Numbers are still checked in code (answer_eval.has_number); the judge grades everything a regex
cannot: whether the reply answers the question, abstains, refuses or corrects the premise well.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from core.llm import structured
from core.settings import get_settings
from evals.golden import GoldenCase

PROMPT = Path("evals/prompts/judge.md").read_text()
CACHE = Path(".cache/judge")


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reasoning: str  # first, so the verdict follows from it
    verdict: Literal["pass", "fail"]


def prompt(case: GoldenCase, row: dict[str, Any]) -> str:
    return PROMPT.format(
        expected_behavior=case.expected_behavior,
        must_not_contain=json.dumps(case.must_not_contain, ensure_ascii=False) or "[]",
        question=case.query,
        expected_answer=case.expected_answer or "(no reference answer)",
        bot_behavior=row.get("behavior", "?"),
        answer=row.get("answer") or "(empty)",
    )


def cached(key: str) -> Verdict | None:
    path = CACHE / f"{key}.json"
    return Verdict.model_validate_json(path.read_text()) if path.exists() else None


def remember(key: str, verdict: Verdict) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / f"{key}.json").write_text(verdict.model_dump_json())


async def judge(case: GoldenCase, row: dict[str, Any]) -> Verdict | None:
    """The judge's verdict on one reply, or None if it never returned a valid one."""
    model = get_settings().judge_model
    text = prompt(case, row)
    key = hashlib.sha256(f"{model}\n{text}".encode()).hexdigest()[:32]
    if hit := cached(key):
        return hit
    messages = [{"role": "user", "content": text}]
    # no temperature: Gemini 3.x rejects it; the cache keeps re-scoring deterministic anyway
    verdict = await structured(model, messages, Verdict, name="judge")
    if verdict is not None:
        remember(key, verdict)
    return verdict
