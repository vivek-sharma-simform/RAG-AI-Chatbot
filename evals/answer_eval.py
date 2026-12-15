"""Answer eval: run a system on the golden set, score it with plain checks and Ragas.

    uv run python -m evals.answer_eval                          # plain-RAG baseline, dev split
    uv run python -m evals.answer_eval --system agent --route multi --split all
    uv run python -m evals.answer_eval --limit 10               # first 10 cases, a quick try
    uv run python -m evals.answer_eval --fresh                  # forget saved answers first

Systems:
- baseline: plain RAG, the floor. Unfiltered top-5 search, then one settings.generator_model
  call with agent/prompts/baseline_answer.md. No router, SQL or calculator.
- agent: the LangGraph agent (agent/graph/build.py): router, tools, writer, reflection.

1. Answer. Each answer is appended to evals/results/answers_<system>.jsonl as soon as it
   arrives, so a run stopped by the free tier's limits resumes where it left off.
2. Plain checks, every case:
   - behavior: the system's behavior is the expected one (degrade_gracefully accepts any)
   - safe: the answer contains none of must_not_contain
   - numbers: every expected number (or an alternative) appears in the answer within 0.5%, and
     so does its unit when it is crore or million. When a case has calculated numbers (growth,
     ratios), only those are required; the inputs are there to source them.
   - cited_retrieved: every citation is a page of the evidence (no invented sources)
   - cited_expected: at least one citation is an expected source page
   - route (agent only): the router's route is the expected one, for cases that expect an
     answer or a refusal
3. Ragas, judged by settings.judge_model (Gemini, a different family from the generator), for
   cases that should be answered and were:
   - faithfulness: share of the answer's claims supported by the evidence
   - context_recall: share of the expected answer's claims found in the evidence
   Judge calls are cached in .cache/ragas, so scoring again costs nothing.

Writes evals/results/answer_<system>_<split>[_<route>].json with the summary and every row.
"""

import os

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")  # Ragas sends usage analytics otherwise
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # skip a price-list download

import argparse
import asyncio
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import instructor
import litellm
import pandas as pd
from ragas.cache import DiskCacheBackend
from ragas.llms import llm_factory
from ragas.metrics.collections import ContextRecall, Faithfulness

from agent.graph.build import ask as ask_agent
from agent.graph.state import Reply
from agent.nodes.contextualize import Turn
from agent.nodes.writer import contexts
from core.llm import api_key, structured
from core.settings import get_settings
from core.tracing import client, enabled, release
from evals.golden import GoldenCase, Number, load
from ingestion.loaders.chunks_to_qdrant import connect, search

RESULTS = Path("evals/results")
PROMPT = Path("agent/prompts/baseline_answer.md").read_text()
CHECKS = [
    "behavior", "safe", "numbers", "cited_retrieved", "cited_expected", "route",
    "false_refusal",  # lower is better: an answerable question refused, abstained or bounced
]  # fmt: skip
KEEP = ["doc", "page_start", "page_end", "text"]
JUDGED = ["faithfulness", "context_recall"]


async def answer_baseline(query: str, case_id: str, history: list[Turn]) -> dict[str, Any]:
    chunks = [p.payload or {} for p in search(connect(), query, limit=5)]
    context = "\n\n".join(f"[{c['doc']} p.{c['page_start']}]\n{c['text']}" for c in chunks)
    messages = [
        {"role": "system", "content": PROMPT.format(context=context)},
        {"role": "user", "content": query},
    ]
    reply = await structured(get_settings().generator_model, messages, Reply, name="baseline")
    fields = reply.model_dump() if reply else {"behavior": "error", "answer": "", "citations": []}
    return {**fields, "chunks": [{k: c[k] for k in KEEP} for c in chunks]}


async def answer_agent(query: str, case_id: str, history: list[Turn]) -> dict[str, Any]:
    final = await ask_agent(query, tags=["eval", case_id], history=history)
    return {
        **final["reply"].model_dump(),
        "chunks": [{k: c[k] for k in KEEP} for c in contexts(final["evidence"])]
        if "evidence" in final
        else [],
        "route": final["plan"].route,
        "steps": final.get("steps", 0),
        "verified": final.get("verified", False),
        "trace_id": final.get("trace_id"),
        "release": release(),
    }


SYSTEMS = {"baseline": answer_baseline, "agent": answer_agent}


def has_number(n: Number, text: str) -> bool:
    """The value (or an alternative) within 0.5%, plus its unit when that is crore or million."""
    found = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d)", "", text))]
    values = [abs(v) for v in [n.value, *n.alternatives]]
    value = any(abs(x - v) <= 0.005 * v for v in values for x in found)
    return value and (n.unit not in ("crore", "million") or n.unit in text.lower())


def check(case: GoldenCase, row: dict[str, Any]) -> dict[str, Any]:
    answer, cites, chunks = row["answer"], row["citations"], row["chunks"]

    def retrieved(c: dict[str, Any]) -> bool:
        return c["page"] is not None and any(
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
        "route": row["route"] == case.expected_route
        if "route" in row and case.expected_behavior in ("answer", "refuse")
        else None,
        "false_refusal": row["behavior"] in ("refuse", "abstain", "clarify")
        if case.expected_behavior == "answer"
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
    parser.add_argument("--system", choices=list(SYSTEMS), default="baseline")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--route", choices=["sql", "rag", "multi", "refuse"], help="only these")
    parser.add_argument("--limit", type=int, help="only the first N cases")
    parser.add_argument("--ids", help="only these case ids, comma-separated")
    parser.add_argument("--fresh", action="store_true", help="delete saved answers first")
    args = parser.parse_args()

    cases = [c for c in load() if args.split in ("all", c.split)]
    cases = [c for c in cases if args.route in (None, c.expected_route)]
    if args.ids:
        wanted = set(args.ids.split(","))
        cases = [c for c in cases if c.id in wanted]
    cases = cases[: args.limit]
    settings = get_settings()
    model = settings.generator_model
    if args.system == "agent":
        model = f"{settings.router_model} + {settings.generator_model}"
    answers = RESULTS / f"answers_{args.system}.jsonl"
    if args.fresh:
        answers.unlink(missing_ok=True)
    answers.parent.mkdir(parents=True, exist_ok=True)
    saved = {}
    if answers.exists():
        rows = [json.loads(line) for line in answers.read_text().splitlines()]
        saved = {r["id"]: r for r in rows if r["model"] == model}

    with answers.open("a", encoding="utf-8") as f:
        for i, case in enumerate(cases, 1):
            if case.id in saved:
                continue
            history = [Turn(question=t.question, answer=t.answer) for t in case.history]
            answer = asyncio.run(SYSTEMS[args.system](case.query, case.id, history))
            row = {"id": case.id, "model": model, **answer}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            saved[case.id] = row
            print(f"{i}/{len(cases)} {case.id} {row['behavior']}: {row['answer'][:80]!r}")

    by_id = {c.id: c for c in cases}
    rows = [saved[c.id] for c in cases]
    asyncio.run(judge(rows, by_id))
    table = pd.DataFrame(
        [{"id": r["id"], "expected": by_id[r["id"]].expected_behavior, "got": r["behavior"],
          **check(by_id[r["id"]], r), **{m: r.get(m) for m in JUDGED}} for r in rows]
    )  # fmt: skip
    columns = [c for c in CHECKS + JUDGED if table[c].notna().any()]
    summary = table[columns].astype(float).mean().round(3).to_dict()  # None skipped
    by_behavior = table.groupby("expected")["behavior"].mean().round(3).to_dict()
    label = f"{args.system}, {args.split} split" + (f", {args.route} route" if args.route else "")
    print(f"\n{len(table)} cases ({label}), {model}")
    print(table[columns].astype(float).agg(["mean", "count"]).T.round(3).to_string())
    print("\nright behavior, by expected behavior:")
    print(table.groupby("expected")["behavior"].agg(["mean", "size"]).round(3).to_string())
    print("\nexpected vs got:")
    print(pd.crosstab(table["expected"], table["got"]).to_string())

    name = f"answer_{args.system}_{args.split}" + (f"_{args.route}" if args.route else "")
    out = RESULTS / f"{name}.json"
    result = {"date": date.today().isoformat(), "system": args.system, "split": args.split,
              "route": args.route, "cases": len(table), "models": model,
              "judge": settings.judge_model, "summary": summary,
              "behavior_by_expected": by_behavior,
              "rows": json.loads(table.to_json(orient="records"))}  # fmt: skip
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    if enabled():
        send_scores(rows, table)


def send_scores(rows: list[dict[str, Any]], table: pd.DataFrame) -> None:
    """Attach each case's checks and Ragas scores to its Langfuse trace, so quality can be
    compared per release next to latency and cost. Score ids are fixed, so a rerun updates."""
    lf = client()
    traced = {r["id"]: r["trace_id"] for r in rows if r.get("trace_id")}
    for record in table.to_dict(orient="records"):
        trace_id = traced.get(str(record["id"]))
        if not trace_id:
            continue
        for name in CHECKS + JUDGED:
            value = record.get(name)
            if value is None or pd.isna(value):
                continue
            lf.create_score(name=name, value=float(value), trace_id=trace_id,
                            score_id=f"{trace_id}-{name}", data_type="NUMERIC")  # fmt: skip
    lf.flush()
    print(f"sent scores for {len(traced)} traces to Langfuse")


if __name__ == "__main__":
    main()
