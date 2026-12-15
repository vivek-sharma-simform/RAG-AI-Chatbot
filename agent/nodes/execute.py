"""execute: run the plan's tool calls in order. No model is involved here.

Searches share a budget of MAX_CHUNKS passages so the writer's prompt stays inside the free
tier's tokens-per-minute limit. Calculator inputs are read from earlier sql_query results, so
the numbers it works on come from Postgres, never from the model.
"""

import asyncio
import time
from functools import cache

from langfuse import observe
from qdrant_client import QdrantClient

from agent.graph.state import AgentState, Calc, Evidence, Step
from agent.tools.calculator import Calculation, CalculationResult, calculate
from agent.tools.sql_query import MetricQuery, MetricResult, sql_query
from agent.tools.vector_search import RERANK_POOL, parse_filters, vector_search
from core.llm import emit
from core.tracing import client
from ingestion.loaders.chunks_to_qdrant import connect

CANDIDATES = 50  # hybrid-search hits per query before reranking (vector_search's default)
MAX_CHUNKS = 8


@cache
def qdrant() -> QdrantClient:
    return connect()


def run_calc(step: Step, results: dict[int, MetricResult]) -> Calc:
    """Resolve each input (a sql_query step and a year) to its value, then calculate.

    Inputs in different units are put in crore first (1 crore = 10 million), so a company that
    reports in million is never compared with one that reports in crore as if they matched.
    """
    assert step.operation and step.inputs  # the router only keeps complete calculator steps
    found: list[tuple[float, str, str]] = []  # value, unit, label
    for i in step.inputs:
        result = results[i.step]
        values = [v for v in result.values if v.fiscal_year == i.fiscal_year]
        q = result.query
        label = f"{q.company} {q.metric} {i.fiscal_year}" if q else "?"
        if not values:
            error = f"no value for {label}"
            return Calc(operation=step.operation, label=label,
                        result=CalculationResult(ok=False, error=error))  # fmt: skip
        found.append((values[0].value, values[0].unit, label))
    units = {unit for _, unit, _ in found}
    if units == {"crore", "million"}:
        found = [(v / 10 if u == "million" else v, "crore", f"{label} (in crore)")
                 for v, u, label in found]  # fmt: skip
    years = None
    if step.operation == "cagr_pct" and len(step.inputs) == 2:
        first, last = (int(i.fiscal_year[-4:]) for i in step.inputs)
        years = last - first
    calc = Calculation(operation=step.operation, values=[v for v, _, _ in found], years=years)
    label = " -> ".join(label for _, _, label in found)
    return Calc(operation=step.operation, label=label, result=calculate(calc))


@observe(name="execute", as_type="chain")
async def execute(state: AgentState) -> AgentState:
    steps = state["plan"].steps
    per_search = max(2, MAX_CHUNKS // max(1, sum(s.tool == "vector_search" for s in steps)))
    evidence = Evidence()
    results: dict[int, MetricResult] = {}
    seen: set[str] = set()
    for number, step in enumerate(steps, 1):
        with client().start_as_current_observation(
            name=step.tool, as_type="tool", input=step.model_dump(exclude_none=True)
        ) as span:
            if step.tool == "vector_search" and step.search_query:
                query = step.search_query
                started = time.monotonic()
                points = await asyncio.to_thread(vector_search, qdrant(), query, per_search)
                found = [p.payload for p in points if p.payload]
                span.update(output=[f"{c['doc']} p.{c['page_start']}" for c in found])
                filters = parse_filters(query)
                emit({"tool": {
                    "tool": "vector_search", "query": query,
                    "companies": filters.companies, "years": filters.fiscal_years,
                    "candidates": CANDIDATES, "reranked": RERANK_POOL, "limit": per_search,
                    "searches": sum(s.tool == "vector_search" for s in steps), "kept": [
                        {"doc": c.payload["doc"], "page": c.payload["page_start"],
                         "section": c.payload.get("section"), "score": round(c.score, 3),
                         "text": " ".join(str(c.payload.get("text", "")).split())[:160]}
                        for c in points if c.payload
                    ],
                    "seconds": round(time.monotonic() - started, 2),
                }})  # fmt: skip
                for p in points:
                    if str(p.id) not in seen and p.payload:
                        seen.add(str(p.id))
                        evidence.chunks.append(p.payload)
            elif step.tool == "sql_query" and step.metric:
                result = await sql_query(MetricQuery(**step.metric.model_dump()))
                span.update(output=result.model_dump(), level="DEFAULT" if result.ok else "ERROR")
                emit({"tool": {
                    "tool": "sql_query", **step.metric.model_dump(), "ok": result.ok,
                    "error": result.error, "values": [
                        {"year": v.fiscal_year, "value": v.value, "unit": v.unit,
                         "doc": v.source.doc, "page": v.source.page} for v in result.values
                    ],
                }})  # fmt: skip
                results[number] = result
                evidence.metrics.append(result)
            elif step.tool == "calculator":
                calc = run_calc(step, results)
                span.update(output=calc.model_dump(),
                            level="DEFAULT" if calc.result.ok else "ERROR")  # fmt: skip
                emit({"tool": {"tool": "calculator", "operation": calc.operation,
                               "label": calc.label, "ok": calc.result.ok,
                               "value": calc.result.value, "formula": calc.result.formula,
                               "error": calc.result.error}})  # fmt: skip
                evidence.calcs.append(calc)
    return {"evidence": evidence, "steps": state.get("steps", 0) + len(steps)}
