"""Retrieval baseline: how well plain hybrid search finds the golden cases' source pages.

    uv run python -m evals.retrieval_baseline              # dev split
    uv run python -m evals.retrieval_baseline --split all

For every golden case with expected sources, run the query through search() with no filters
(the agent's router will add company and year filters later; this is the floor). A retrieved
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
from datetime import date
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient

from core.settings import get_settings
from evals.golden import GoldenCase, Source, load, printed
from ingestion.loaders.chunks_to_qdrant import Encoder, search

OUT = Path("evals/results/retrieval_baseline.json")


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
    args = parser.parse_args()

    cases = [c for c in load() if c.expected_sources and args.split in ("all", c.split)]
    settings = get_settings()
    api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    client = QdrantClient(url=settings.qdrant_url, api_key=api_key)
    encoder = Encoder()

    rows = []
    for case in cases:
        points = search(client, encoder, case.query, limit=10)
        rows.append(score(case, [p.payload or {} for p in points]))

    metrics = ["hit@5", "mrr@10", "recall@5", "precision@5", "doc@5", "numbers@5"]
    summary = {}
    for m in metrics:
        values = [float(r[m]) for r in rows if r[m] is not None]
        summary[m] = round(sum(values) / len(values), 3)
    with_numbers = sum(r["numbers@5"] is not None for r in rows)
    print(f"{len(rows)} cases ({args.split} split; {with_numbers} with numbers)")
    for m in metrics:
        print(f"  {m:12} {summary[m]:.3f}")
    by_route = {}
    for route in sorted({r["route"] for r in rows}):
        group = [r for r in rows if r["route"] == route]
        by_route[route] = round(sum(r["hit@5"] for r in group) / len(group), 3)
        print(f"  hit@5 for {route} questions: {by_route[route]:.3f} ({len(group)} cases)")
    for r in rows:
        if not r["hit@5"]:
            print(f"  miss {r['id']}: {r['query'][:70]!r} -> {r['top5'][0]}")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    result = {"date": date.today().isoformat(), "split": args.split, "cases": len(rows),
              "search": "hybrid dense+bm25, RRF, top 20 each, no filters",
              "note": "RRF ties are not ordered consistently, so ranks can move by about one",
              "summary": summary,
              "hit@5_by_route": by_route, "rows": rows}  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
