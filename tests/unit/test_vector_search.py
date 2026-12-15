"""The rule-based filters behind vector_search."""

import pytest

from agent.tools.vector_search import parse_filters


@pytest.mark.parametrize(
    ("query", "companies", "years"),
    [
        ("What was TCS revenue in FY2025?", ["tcs"], ["FY2025"]),
        ("Compare Infosys and TCS margins in FY 2024", ["tcs", "infosys"], ["FY2024"]),
        ("HCLTech EPS FY26", ["hcltech"], ["FY2026"]),
        ("Tech Mahindra attrition from FY2024 to FY2026", ["techmahindra"],
         ["FY2024", "FY2025", "FY2026"]),
        ("Mindtree's standalone revenue in FY2025", ["ltimindtree"], ["FY2025"]),
        ("Oracle Financial Services profit", ["ofss"], []),
        # look-alikes are other companies: no filter
        ("What was HCL Infosystems' revenue in FY2025?", [], ["FY2025"]),
        ("What was Larsen & Toubro's revenue?", [], []),
        ("What was Mahindra & Mahindra's profit?", [], []),
        ("What was Oracle Corporation's revenue in FY2026?", [], ["FY2026"]),
        ("TCS revenue in FY2020", ["tcs"], []),  # outside the corpus: no year filter
    ],
)  # fmt: skip
def test_parse_filters(query: str, companies: list[str], years: list[str]) -> None:
    f = parse_filters(query)
    assert f.companies == companies
    assert f.fiscal_years == years


def test_growth_years_adds_the_year_before() -> None:
    query = "How much did HCLTech's revenue grow in FY2026?"
    assert parse_filters(query).fiscal_years == ["FY2026"]
    assert parse_filters(query, growth_years=True).fiscal_years == ["FY2025", "FY2026"]


def test_rerank_points_orders_by_cross_encoder(monkeypatch: pytest.MonkeyPatch) -> None:
    from collections.abc import Iterable

    from qdrant_client import models

    from agent.tools import vector_search as vs

    class FakeEncoder:
        def rerank(self, query: str, texts: list[str]) -> Iterable[float]:
            return [float(len(t)) for t in texts]  # longer text = more relevant

    monkeypatch.setattr(vs, "reranker", lambda model: FakeEncoder())
    points = [
        models.ScoredPoint(id=i, version=0, score=0.0, payload={"text": "x" * n})
        for i, n in enumerate([1, 3, 2])
    ]
    best = vs.rerank_points("q", points, limit=2)
    assert [p.id for p in best] == [1, 2]
    assert best[0].score == 3.0


def test_vector_search_reranks_the_fused_pool_once(monkeypatch: pytest.MonkeyPatch) -> None:
    from qdrant_client import models

    from agent.tools import vector_search as vs

    calls: list[int] = []

    def fake_search(*args: object, limit: int = 5, **kwargs: object) -> list[models.ScoredPoint]:
        calls.append(limit)
        return [models.ScoredPoint(id=i, version=0, score=0.0, payload={"text": "t"})
                for i in range(limit)]  # fmt: skip

    monkeypatch.setattr(vs, "search", fake_search)
    monkeypatch.setattr(vs, "rerank_points", lambda q, pts, limit, model: pts[:limit])
    hits = vs.vector_search(None, "TCS revenue FY2025", limit=5)  # type: ignore[arg-type]
    assert calls == [vs.RERANK_POOL]  # one search for the pool, no recursion
    assert len(hits) == 5
