"""The golden dataset: schema, loading and checks.

    uv run python -m evals.golden          # validate evals/datasets/golden.jsonl and print the mix

Checks: unique IDs, ids match the behaviour (pos-/neg-), every cited page exists in the report
(data/manifest.csv), and every expected number and its alternatives are printed on one of the
case's cited pages (read from data/interim, so this check does not trust the step 4 extractor).
"""

import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

GOLDEN = Path("evals/datasets/golden.jsonl")
MANIFEST = Path("data/manifest.csv")
INTERIM_DIR = Path("data/interim")

Behavior = Literal[
    "answer", "abstain", "refuse", "clarify", "correct_premise", "degrade_gracefully"
]


class Source(BaseModel):
    doc: str  # e.g. "tcs_annual-report_fy2025"
    page: int  # PDF page number, as in the chunk payloads


class Number(BaseModel):
    value: float
    unit: str  # "crore", "million", "rupees", "percent", "count"
    fiscal_year: str | None = None
    basis: Literal["standalone", "consolidated"] | None = None
    derived: bool = False  # calculated (growth, CAGR, unit conversion), so not printed anywhere
    # Other correct values: another definition, basis or scale (1,186.05 million = 1.186 bn).
    alternatives: list[float] = []


class HistoryTurn(BaseModel):
    """An earlier turn of the conversation, for follow-up cases ("And in FY2024?")."""

    question: str
    answer: str = ""


class GoldenCase(BaseModel):
    id: str = Field(pattern=r"^(pos|neg)-\d{3}$")
    category: str
    query: str
    history: list[HistoryTurn] = []  # earlier turns, oldest first; most cases have none
    expected_behavior: Behavior
    expected_route: Literal["sql", "rag", "multi", "refuse", "live"]
    expected_answer: str = ""
    expected_numbers: list[Number] = []
    expected_sources: list[Source] = []
    must_not_contain: list[str] = []
    split: Literal["dev", "test"] = "dev"
    reviewed: bool = False  # True once a person has checked it against the PDF
    notes: str = ""


def load(path: Path = GOLDEN) -> list[GoldenCase]:
    with path.open(encoding="utf-8") as f:
        return [GoldenCase.model_validate_json(line) for line in f if line.strip()]


def page_counts() -> dict[str, int]:
    with MANIFEST.open(encoding="utf-8") as f:
        rows = csv.DictReader(f)
        return {row["filename"].removesuffix(".pdf"): int(row["pages"]) for row in rows}


def page_text(doc: str, page: int) -> str:
    with (INTERIM_DIR / f"{doc}.jsonl").open(encoding="utf-8") as f:
        blocks = [json.loads(line) for line in f]
    return "\n".join(b["text"] for b in blocks if b["page"] == page)


def printed(value: float, text: str) -> bool:
    """True if the number appears in the text, ignoring thousands separators (2,55,324)."""
    digits = re.sub(r"(?<=\d),(?=\d)", "", text)
    forms = {f"{value:.2f}", f"{value:.1f}", f"{value:g}"}
    if value == int(value):
        forms.add(str(int(value)))
    return any(re.search(rf"(?<![\d.]){re.escape(f)}(?![\d])", digits) for f in forms)


def problems(cases: list[GoldenCase]) -> list[str]:
    out = []
    ids = Counter(c.id for c in cases)
    out += [f"{i}: duplicate id" for i, n in ids.items() if n > 1]
    pages = page_counts()
    for c in cases:
        positive = c.expected_behavior == "answer"
        if c.id.startswith("pos") != positive:
            out.append(f"{c.id}: pos- ids are for expected_behavior 'answer' only")
        if positive and not c.expected_sources:
            out.append(f"{c.id}: a positive case needs expected_sources")
        for s in c.expected_sources:
            if s.doc not in pages or not 1 <= s.page <= pages[s.doc]:
                out.append(f"{c.id}: {s.doc} p{s.page} does not exist")
        texts = [page_text(s.doc, s.page) for s in c.expected_sources if s.doc in pages]
        for n in c.expected_numbers:
            for v in [n.value, *n.alternatives] if not n.derived else []:
                if not any(printed(v, t) for t in texts):
                    out.append(f"{c.id}: {v:g} not printed on any cited page")
    return out


def main() -> None:
    cases = load()
    for p in problems(cases):
        print("PROBLEM", p)
    pos = sum(c.id.startswith("pos") for c in cases)
    neg = len(cases) - pos
    print(f"{len(cases)} cases: {pos} positive ({pos / len(cases):.0%}), {neg} negative")
    print("reviewed:", sum(c.reviewed for c in cases))
    print("split:", dict(Counter(c.split for c in cases)))
    print("categories:", dict(Counter(c.category for c in cases).most_common()))
    docs = Counter(s.doc.split("_")[0] for c in cases for s in c.expected_sources[:1])
    print("companies (positives):", dict(docs.most_common()))


if __name__ == "__main__":
    main()
