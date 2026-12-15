"""Latency, cost and quality per release, from Langfuse's metrics API.

    uv run python -m evals.release_report              # the last 30 days
    uv run python -m evals.release_report --days 7

Release is the git commit each trace was made with (core/tracing.release()). Latency is per
question (the "ask" span); cost is what the LLM calls would cost at paid-tier prices; quality
is the average of the scores evals/answer_eval.py attached to the traces.
"""

import argparse
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pandas as pd

from core.settings import get_settings


def metrics(query: dict[str, Any]) -> list[dict[str, Any]]:
    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        raise SystemExit("set LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY in .env")
    auth = (s.langfuse_public_key.get_secret_value(), s.langfuse_secret_key.get_secret_value())
    response = httpx.get(f"{s.langfuse_host}/api/public/v2/metrics",
                         params={"query": json.dumps(query)}, auth=auth, timeout=30)  # fmt: skip
    response.raise_for_status()
    rows: list[dict[str, Any]] = response.json()["data"]
    return rows


def report(days: int) -> pd.DataFrame:
    now = datetime.now(UTC)
    window = {"fromTimestamp": (now - timedelta(days=days)).isoformat(),
              "toTimestamp": now.isoformat()}  # fmt: skip

    def where(column: str, value: str) -> list[dict[str, str]]:
        return [{"column": column, "operator": "=", "value": value, "type": "string"}]

    questions = metrics({
        "view": "observations", "dimensions": [{"field": "version"}],
        "filters": where("name", "ask"),
        "metrics": [{"measure": "count", "aggregation": "count"},
                    {"measure": "latency", "aggregation": "p50"},
                    {"measure": "latency", "aggregation": "p95"}], **window,
    })  # fmt: skip
    llm = metrics({
        "view": "observations", "dimensions": [{"field": "version"}],
        "filters": where("type", "GENERATION"),
        "metrics": [{"measure": "totalCost", "aggregation": "sum"},
                    {"measure": "totalTokens", "aggregation": "sum"}], **window,
    })  # fmt: skip
    scores = metrics({
        "view": "scores-numeric", "dimensions": [{"field": "name"}, {"field": "traceRelease"}],
        "metrics": [{"measure": "value", "aggregation": "avg"}], "filters": [], **window,
    })  # fmt: skip

    table = pd.DataFrame(questions).rename(columns={
        "version": "release", "count_count": "questions",
        "p50_latency": "p50_s", "p95_latency": "p95_s"})  # fmt: skip
    if table.empty:
        return table
    table[["p50_s", "p95_s"]] = table[["p50_s", "p95_s"]] / 1000
    cost = pd.DataFrame(llm).rename(columns={"version": "release", "sum_totalCost": "cost_usd",
                                             "sum_totalTokens": "tokens"})  # fmt: skip
    table = table.merge(cost, on="release", how="left")
    table["usd_per_question"] = table["cost_usd"] / table["questions"]
    table["tokens_per_question"] = table["tokens"] / table["questions"]
    if scores:
        quality = (pd.DataFrame(scores)
                   .pivot_table(index="traceRelease", columns="name", values="avg_value")
                   .rename_axis(index="release", columns=None).reset_index())  # fmt: skip
        table = table.merge(quality, on="release", how="left")
    keep = ["release", "questions", "p50_s", "p95_s", "usd_per_question", "tokens_per_question"]
    rest = [c for c in table.columns if c not in [*keep, "cost_usd", "tokens"]]
    return table[keep + rest].round(4)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    table = report(args.days)
    print("no traces yet" if table.empty else table.to_string(index=False))


if __name__ == "__main__":
    main()
