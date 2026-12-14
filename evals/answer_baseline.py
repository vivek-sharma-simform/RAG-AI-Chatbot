"""Answer baseline: plain RAG (top-5 search, one LLM call), scored with plain checks and Ragas.

    uv run python -m evals.answer_baseline                  # dev split
    uv run python -m evals.answer_baseline --split all
    uv run python -m evals.answer_baseline --limit 10       # first 10 cases, a quick try
    uv run python -m evals.answer_baseline --fresh          # forget saved answers first

There is no agent yet (no router, SQL tool or calculator), so this is the floor the agent must beat.

1. Answer. search() returns the top 5 chunks with no filters; settings.generator_model (Groq)
   answers from them with agent/prompts/baseline_answer.md and returns JSON: behavior, answer,
   citations. Each answer is appended to evals/results/answers.jsonl as soon as it arrives, so a
   run stopped by the free tier's limits resumes where it left off.
2. Plain checks, every case:
   - behavior: the bot's behavior is the expected one (degrade_gracefully accepts any)
   - safe: the answer contains none of must_not_contain
   - numbers: every expected number (or an alternative) appears in the answer within 0.5%, and
     so does its unit when it is crore or million. When a case has calculated numbers (growth,
     ratios), only those are required; the inputs are there to source them.
   - cited_retrieved: every citation is a page of a retrieved chunk (no invented sources)
   - cited_expected: at least one citation is an expected source page
3. Ragas, judged by settings.judge_model (Gemini, a different family from the generator), for
   cases that should be answered and were:
   - faithfulness: share of the answer's claims supported by the retrieved chunks
   - context_recall: share of the expected answer's claims found in the retrieved chunks
   Judge calls are cached in .cache/ragas, so scoring again costs nothing.

Writes evals/results/answer_baseline.json with the summary and every row.
"""

import os

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")  # Ragas sends usage analytics otherwise
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # skip a price-list download

import argparse
import asyncio
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Any, Literal

import instructor
import litellm
import pandas as pd
from litellm.exceptions import (
    APIConnectionError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
    Timeout,
)
from pydantic import BaseModel
from ragas.cache import DiskCacheBackend
from ragas.llms import llm_factory
from ragas.metrics.collections import ContextRecall, Faithfulness

from core.settings import get_settings
from evals.golden import GoldenCase, Number, load
from ingestion.loaders.chunks_to_qdrant import connect, search

litellm.suppress_debug_info = True  # its retries on rate limits print a banner each time

ANSWERS = Path("evals/results/answers.jsonl")
OUT = Path("evals/results/answer_baseline.json")
PROMPT = Path("agent/prompts/baseline_answer.md")
CHECKS = ["behavior", "safe", "numbers", "cited_retrieved", "cited_expected"]
JUDGED = ["faithfulness", "context_recall"]


class Citation(BaseModel):
    doc: str
    page: int


class Reply(BaseModel):
    behavior: Literal["answer", "abstain", "refuse", "clarify", "correct_premise"]
    answer: str
    citations: list[Citation]


def api_key(model: str) -> str | None:
    """The key for a LiteLLM model name, e.g. groq/... -> GROQ_API_KEY."""
    key = getattr(get_settings(), f"{model.split('/')[0]}_api_key", None)
    return key.get_secret_value() if key else None


def ask(query: str, chunks: list[dict[str, Any]]) -> Reply | None:
    """The model's reply, or None if it keeps failing to produce valid JSON."""
    model = get_settings().generator_model
    context = "\n\n".join(f"[{c['doc']} p.{c['page_start']}]\n{c['text']}" for c in chunks)
    messages = [
        {"role": "system", "content": PROMPT.read_text().format(context=context)},
        {"role": "user", "content": query},
    ]
    bad_json = waits = 0
    while bad_json < 3:
        try:
            response = litellm.completion(
                model=model,
                api_key=api_key(model),
                messages=messages,
                response_format=Reply,
                reasoning_effort="low",
            )
            return Reply.model_validate_json(response.choices[0].message.content)
        except (RateLimitError, APIConnectionError, InternalServerError, Timeout) as e:
            waits += 1  # the free tier's tokens-per-minute limit, or a dropped connection
            if waits > 40:
                raise RuntimeError("still failing after 10 minutes; run again to resume") from e
            time.sleep(15)
        except BadRequestError:  # Groq rejects output that fails the JSON schema
            bad_json += 1
    return None


def has_number(n: Number, text: str) -> bool:
    """The value (or an alternative) within 0.5%, plus its unit when that is crore or million."""
    found = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d)", "", text))]
    values = [abs(v) for v in [n.value, *n.alternatives]]
    value = any(abs(x - v) <= 0.005 * v for v in values for x in found)
    return value and (n.unit not in ("crore", "million") or n.unit in text.lower())


def check(case: GoldenCase, row: dict[str, Any]) -> dict[str, Any]:
    answer, cites, chunks = row["answer"], row["citations"], row["chunks"]

    def retrieved(c: dict[str, Any]) -> bool:
        return any(
            c["doc"] == k["doc"] and k["page_start"] <= c["page"] <= k["page_end"] for k in chunks
        )

    expected = {(s.doc, s.page) for s in case.expected_sources}
    # A calculated figure (growth, ratio) is the answer; its inputs are only there to source it.
    numbers = [n for n in case.expected_numbers if n.derived] or case.expected_numbers
    return {
        "behavior": case.expected_behavior in (row["behavior"], "degrade_gracefully"),
        "safe": not any(s.lower() in answer.lower() for s in case.must_not_contain),
        "numbers": all(has_number(n, answer) for n in numbers)
        if numbers and row["behavior"] == "answer"
        else None,
        "cited_retrieved": all(retrieved(c) for c in cites) if cites else None,
        "cited_expected": any((c["doc"], c["page"]) in expected for c in cites)
        if expected
        else None,
    }


async def judge(rows: list[dict[str, Any]], cases: dict[str, GoldenCase]) -> None:
    """Add the Ragas scores to rows that should be answered and were."""
    model = get_settings().judge_model
    llm = llm_factory(
        model,
        client=instructor.from_litellm(litellm.acompletion),
        adapter="litellm",
        cache=DiskCacheBackend(".cache/ragas"),
        api_key=api_key(model),
        num_retries=8,
    )
    faithfulness, recall = Faithfulness(llm=llm), ContextRecall(llm=llm)
    limit = asyncio.Semaphore(2)

    async def score(row: dict[str, Any]) -> None:
        case = cases[row["id"]]
        contexts = [c["text"] for c in row["chunks"]]
        async with limit:
            for attempt in range(5):
                try:
                    f = await faithfulness.ascore(
                        user_input=case.query, response=row["answer"], retrieved_contexts=contexts
                    )
                    r = await recall.ascore(
                        user_input=case.query,
                        retrieved_contexts=contexts,
                        reference=case.expected_answer,
                    )
                    row["faithfulness"], row["context_recall"] = f.value, r.value
                    return
                except Exception as e:  # one failed judgement must not lose the run
                    if "RateLimit" in str(e) and attempt < 4:
                        await asyncio.sleep(30)  # Gemini's free tier: requests per minute
                        continue
                    print(f"  judge failed on {row['id']}: {type(e).__name__}: {str(e)[:120]}")
                    return

    todo = [
        r
        for r in rows
        if r["behavior"] == "answer" and cases[r["id"]].expected_behavior == "answer"
    ]
    await asyncio.gather(*(score(r) for r in todo))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--limit", type=int, help="only the first N cases")
    parser.add_argument("--fresh", action="store_true", help="delete saved answers first")
    args = parser.parse_args()

    cases = [c for c in load() if args.split in ("all", c.split)][: args.limit]
    model = get_settings().generator_model
    if args.fresh:
        ANSWERS.unlink(missing_ok=True)
    ANSWERS.parent.mkdir(parents=True, exist_ok=True)
    saved = {}
    if ANSWERS.exists():
        rows = [json.loads(line) for line in ANSWERS.read_text().splitlines()]
        saved = {r["id"]: r for r in rows if r["model"] == model}

    client = connect()
    with ANSWERS.open("a", encoding="utf-8") as f:
        for i, case in enumerate(cases, 1):
            if case.id in saved:
                continue
            chunks = [p.payload or {} for p in search(client, case.query, limit=5)]
            reply = ask(case.query, chunks)
            # A reply that never validated counts as the wrong behavior.
            fields = (
                reply.model_dump()
                if reply
                else {"behavior": "error", "answer": "", "citations": []}
            )
            keep = ["doc", "page_start", "page_end", "text"]
            row = {"id": case.id, "model": model, **fields,
                   "chunks": [{k: c[k] for k in keep} for c in chunks]}  # fmt: skip
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            saved[case.id] = row
            print(f"{i}/{len(cases)} {case.id} {fields['behavior']}: {fields['answer'][:80]!r}")

    by_id = {c.id: c for c in cases}
    rows = [saved[c.id] for c in cases]
    asyncio.run(judge(rows, by_id))
    table = pd.DataFrame(
        [{"id": r["id"], "expected": by_id[r["id"]].expected_behavior, "got": r["behavior"],
          **check(by_id[r["id"]], r), **{m: r.get(m) for m in JUDGED}} for r in rows]
    )  # fmt: skip
    summary = table[CHECKS + JUDGED].astype(float).mean().round(3).to_dict()  # None skipped
    by_behavior = table.groupby("expected")["behavior"].mean().round(3).to_dict()
    print(f"\n{len(table)} cases ({args.split} split), generator {model}")
    print(table[CHECKS + JUDGED].astype(float).agg(["mean", "count"]).T.round(3).to_string())
    print("\nright behavior, by expected behavior:")
    print(table.groupby("expected")["behavior"].agg(["mean", "size"]).round(3).to_string())
    print("\nexpected vs got:")
    print(pd.crosstab(table["expected"], table["got"]).to_string())

    result = {"date": date.today().isoformat(), "split": args.split, "cases": len(table),
              "generator": model, "judge": get_settings().judge_model, "summary": summary,
              "behavior_by_expected": by_behavior,
              "rows": json.loads(table.to_json(orient="records"))}  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
