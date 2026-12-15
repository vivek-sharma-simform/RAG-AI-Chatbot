"""Retrieval baseline: how well plain hybrid search finds the golden cases' source pages.

    uv run python -m evals.retrieval_baseline              # dev split, plain search (the floor)
    uv run python -m evals.retrieval_baseline --split all
    uv run python -m evals.retrieval_baseline --filters --name filters    # a Phase 3 experiment

For every golden case with expected sources, run the query through vector_search(). With no
options that is plain hybrid search with no filters; the options switch on one Phase 3 change
each, so every experiment is measured against the same floor. A retrieved
chunk is a hit if it comes from an expected document and its page range covers the page.

Metrics, averaged over cases:
- hit@5: at least one expected page in the top 5
- MRR@10: 1 / rank of the first hit in the top 10 (0 if none)
- recall@5: share of a case's expected pages found in the top 5
- precision@5: share of the top 5 chunks that hit an expected page
- doc@5: at least one top-5 chunk from the right report (separates "wrong company or year"
  from "right report, wrong page")
- numbers@5: every expected (printed, not derived) number appears in the top-5 chunks' text.
  Facts repeat across pages (revenue is in the board's report and the P&L) but a case cites
  one page, so the page metrics undercount. Only for cases with numbers; small numbers like
  35 can match by chance, so read it next to hit@5, not instead of it.

hit@5 is also split by expected route: SQL questions will be answered from Postgres, so their
retrieval score matters less than for RAG questions.

Writes evals/results/retrieval_baseline.json with the summary and each case's ranks.
"""

import argparse
import json
import time
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from agent.tools.vector_search import vector_search
from evals.golden import GoldenCase, Source, load, printed
from ingestion.loaders.chunks_to_qdrant import connect

RESULTS = Path("evals/results")


def matches(payload: dict[str, Any], source: Source) -> bool:
    return bool(
        payload["doc"] == source.doc and payload["page_start"] <= source.page <= payload["page_end"]
    )


def score(case: GoldenCase, payloads: list[dict[str, Any]]) -> dict[str, Any]:
    sources = case.expected_sources
    hits = [any(matches(p, s) for s in sources) for p in payloads]
    first = next((i + 1 for i, hit in enumerate(hits) if hit), None)
    found = [s for s in sources if any(matches(p, s) for p in payloads[:5])]
    docs = {s.doc for s in sources}
    numbers = [n for n in case.expected_numbers if not n.derived]
    texts = [p["text"] for p in payloads[:5]]
    return {
        "id": case.id,
        "route": case.expected_route,
        "query": case.query,
        "first_hit_rank": first,
        "hit@5": first is not None and first <= 5,
        "mrr@10": 1 / first if first else 0.0,
        "recall@5": len(found) / len(sources),
        "precision@5": sum(hits[:5]) / 5,
        "doc@5": any(p["doc"] in docs for p in payloads[:5]),
        "numbers@5": all(any(printed(n.value, t) for t in texts) for n in numbers)
        if numbers
        else None,
        "top5": [f"{p['doc']} p{p['page_start']}" for p in payloads[:5]],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--name", default="baseline", help="label for the results file")
    parser.add_argument("--filters", action="store_true", help="company and year filters")
    parser.add_argument("--growth-years", action="store_true", help="add the year before")
    parser.add_argument("--balanced", action="store_true", help="split results by company")
    parser.add_argument("--candidates", type=int, default=20, help="per vector, before fusion")
    parser.add_argument("--rerank", type=int, default=0, help="re-score this many with a reranker")
    parser.add_argument("--rerank-model", default="BAAI/bge-reranker-base")
    args = parser.parse_args()
    options = {"filters": args.filters, "growth_years": args.growth_years,
               "balanced": args.balanced, "candidates": args.candidates,
               "rerank": args.rerank, "rerank_model": args.rerank_model}  # fmt: skip

    cases = [c for c in load() if c.expected_sources and args.split in ("all", c.split)]
    client = connect()
    started = time.perf_counter()
    rows = [
        score(c, [p.payload or {} for p in vector_search(client, c.query, limit=10, **options)])
        for c in cases
    ]
    ms = round(1000 * (time.perf_counter() - started) / len(cases))

    df = pd.DataFrame(rows)
    metrics = ["hit@5", "mrr@10", "recall@5", "precision@5", "doc@5", "numbers@5"]
    summary = df[metrics].astype(float).mean().round(3).to_dict()  # NaN (no numbers) skipped
    by_route = df.groupby("route")["hit@5"].mean().round(3).to_dict()
    print(f"{args.name}: {len(df)} cases ({args.split} split), {ms} ms a query, {options}")
    print(pd.Series(summary).to_string())
    print(df.groupby("route")["hit@5"].agg(["mean", "size"]).round(3).to_string())
    for r in rows:
        if not r["hit@5"]:
            print(f"  miss {r['id']}: {r['query'][:70]!r} -> {r['top5'][0]}")

    out = RESULTS / f"retrieval_{args.name}_{args.split}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    result = {"date": date.today().isoformat(), "split": args.split, "cases": len(rows),
              "name": args.name, "options": options, "ms_per_query": ms,
              "search": "hybrid dense+bm25 fused with RRF",
              "note": "RRF ties are not ordered consistently, so ranks can move by about one",
              "summary": summary,
              "hit@5_by_route": by_route, "rows": rows}  # fmt: skip
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
