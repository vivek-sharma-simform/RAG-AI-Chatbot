"""vector_search: hybrid search over report text, narrowed to the companies and years asked about.

The filters come from plain rules, not an LLM, so they are free, instant and testable:

- Companies: each covered company's names and short forms. Look-alikes are left out on purpose:
  "HCL Infosystems", "Larsen & Toubro", "Mahindra & Mahindra" and "Oracle Corporation" are
  different companies, so they match nothing and the search stays unfiltered.
- Fiscal years: FY2025, FY 2025, FY25 or "fiscal 2025". With two or more years, the years in
  between are added (FY2024 to FY2026 includes FY2025). With `growth_years`, a question about
  growth or change also gets the year before, whose report holds the starting figure.
- With two or more companies, `balanced` splits the results evenly between them, so a
  comparison gets passages about each company instead of five about one.
- With `rerank`, the top `rerank` fused results are re-scored by a cross-encoder, which reads
  the question and each passage together, and the best `limit` are returned.
"""

import re
from functools import cache
from itertools import zip_longest

from fastembed.rerank.cross_encoder import TextCrossEncoder
from pydantic import BaseModel
from qdrant_client import QdrantClient, models

from ingestion.loaders.chunks_to_qdrant import search

COMPANIES = {
    "tcs": r"tcs|tata consultancy",
    "infosys": r"infosys",
    "hcltech": r"hcltech|hcl tech(nologies)?",
    "wipro": r"wipro",
    "techmahindra": r"tech ?mahindra|techm",
    "ltimindtree": r"ltimindtree|lti ?mindtree|mindtree|lti",
    "persistent": r"persistent",
    "coforge": r"coforge",
    "mphasis": r"mphasis",
    "ofss": r"oracle financial( services)?|ofss",
}
YEARS = re.compile(r"\b(?:fy|fiscal(?: year)?)\s?(?:20)?(\d{2})\b", re.IGNORECASE)
CHANGE = re.compile(r"\b(grow|grew|change|increase|decrease|rise|rose|fall|fell|declin)", re.I)
FIRST_YEAR, LAST_YEAR = 2024, 2026  # the corpus
# Chosen in Phase 3 (evals/README.md): the best accuracy for the latency on a CPU.
RERANKER = "BAAI/bge-reranker-base"
RERANK_POOL = 20


class SearchFilters(BaseModel):
    companies: list[str] = []
    fiscal_years: list[str] = []


def parse_filters(query: str, growth_years: bool = False) -> SearchFilters:
    """The covered companies and fiscal years a question names, in the payload's spelling."""
    companies = [
        slug
        for slug, names in COMPANIES.items()
        if re.search(rf"(?<![\w&]){names}(?![\w&])", query, re.IGNORECASE)
    ]
    years = sorted({2000 + int(y) for y in YEARS.findall(query)})
    if years:
        years = list(range(years[0], years[-1] + 1))
        if growth_years and CHANGE.search(query):
            years.insert(0, years[0] - 1)
    in_corpus = [f"FY{y}" for y in years if FIRST_YEAR <= y <= LAST_YEAR]
    return SearchFilters(companies=companies, fiscal_years=in_corpus)


@cache
def reranker(model: str) -> TextCrossEncoder:
    """`model` is a fastembed model name, or `name@folder` for a local copy of that model
    (such as an int8-quantised one); the copy keeps the name's tokenizer and config."""
    name, _, folder = model.partition("@")
    return TextCrossEncoder(name, specific_model_path=folder or None)


def rerank_points(
    query: str, points: list[models.ScoredPoint], limit: int, model: str = RERANKER
) -> list[models.ScoredPoint]:
    """The best `limit` points by cross-encoder score, each point's score replaced by it."""
    texts = [(p.payload or {}).get("text", "") for p in points]
    scores = list(reranker(model).rerank(query, texts))
    for p, score in zip(points, scores, strict=True):
        p.score = score
    return sorted(points, key=lambda p: p.score, reverse=True)[:limit]


def vector_search(
    client: QdrantClient,
    query: str,
    limit: int = 5,
    candidates: int = 50,
    filters: bool = True,
    growth_years: bool = False,
    balanced: bool = False,
    rerank: int = RERANK_POOL,
    rerank_model: str = RERANKER,
) -> list[models.ScoredPoint]:
    """Search the report text; see the module docstring for the options."""
    if rerank:
        pool = vector_search(
            client, query, rerank, candidates, filters, growth_years, balanced, rerank=0
        )
        return rerank_points(query, pool, limit, rerank_model)
    if not filters:
        return search(client, query, limit=limit, candidates=candidates)
    f = parse_filters(query, growth_years)
    years = f.fiscal_years or None
    if balanced and len(f.companies) > 1:
        share = -(-limit // len(f.companies))  # ceiling division
        per_company = [
            search(client, query, c, years, limit=share, candidates=candidates) for c in f.companies
        ]
        merged = [p for group in zip_longest(*per_company) for p in group if p is not None]
        return merged[:limit]
    return search(client, query, f.companies or None, years, limit=limit, candidates=candidates)
