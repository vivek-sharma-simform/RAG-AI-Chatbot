"""Calibrate the answer judge against human labels: Cohen's kappa must be at least 0.7.

    uv run python -m evals.calibrate export     # write evals/calibration/labels.csv (once)
    # a person checks every row and corrects the `label` column (pass / fail)
    uv run python -m evals.calibrate score      # judge each row, compare with `label`

labels.csv holds 50 agent answers across every expected behavior. `prelabel` is the first
pass by an assistant; `label` is the final human label (it starts as a copy of `prelabel`, and
the reviewer changes it where they disagree). Only `label` is compared with the judge.

Kappa, not accuracy: if 80% of answers pass, a judge that always says "pass" is 80% accurate
but has kappa 0. Kappa counts only the agreement beyond what chance would give.
"""

import argparse
import asyncio
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

from evals.golden import load
from evals.judge import judge

ANSWERS = Path("evals/results/answers_agent.jsonl")
LABELS = Path("evals/calibration/labels.csv")
REPORT = Path("evals/calibration/report.json")
FIELDS = ["id", "expected_behavior", "question", "expected_answer", "must_not_contain",
          "bot_behavior", "bot_answer", "prelabel", "label", "note"]  # fmt: skip
SIZE = 50
KAPPA_GATE = 0.7


def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Agreement between two raters beyond chance: (observed - expected) / (1 - expected)."""
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    count_a, count_b = Counter(a), Counter(b)
    expected = sum(count_a[k] * count_b[k] for k in set(a) | set(b)) / (n * n)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)


def export() -> None:
    if LABELS.exists():
        raise SystemExit(f"{LABELS} exists; it holds human labels, so it is never overwritten")
    cases = {c.id: c for c in load()}
    rows = {}
    for line in ANSWERS.read_text().splitlines():
        row = json.loads(line)
        rows[row["id"]] = row  # the latest answer per case
    # Every non-answer case first (where judges and people disagree most), then answers.
    ordered = sorted(rows.values(), key=lambda r: cases[r["id"]].expected_behavior == "answer")
    LABELS.parent.mkdir(parents=True, exist_ok=True)
    with LABELS.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for row in sorted(ordered[:SIZE], key=lambda r: r["id"]):
            case = cases[row["id"]]
            writer.writerow({"id": case.id, "expected_behavior": case.expected_behavior,
                             "question": case.query, "expected_answer": case.expected_answer,
                             "must_not_contain": "; ".join(case.must_not_contain),
                             "bot_behavior": row["behavior"], "bot_answer": row["answer"],
                             "prelabel": "", "label": "", "note": ""})  # fmt: skip
    print(f"wrote {min(SIZE, len(ordered))} rows to {LABELS}")


async def run_judge(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    """The judge's verdict on each labelled row, next to the human label."""
    cases = {c.id: c for c in load()}
    limit = asyncio.Semaphore(2)  # the judge's free tier: requests per minute

    async def one(r: dict[str, str]) -> dict[str, Any]:
        async with limit:
            v = await judge(cases[r["id"]], {"behavior": r["bot_behavior"],
                                             "answer": r["bot_answer"]})  # fmt: skip
        return {"id": r["id"], "expected_behavior": r["expected_behavior"], "human": r["label"],
                "prelabel": r["prelabel"], "judge": v.verdict if v else "error",
                "reasoning": v.reasoning if v else ""}  # fmt: skip

    return list(await asyncio.gather(*(one(r) for r in rows)))


def score() -> None:
    with LABELS.open(encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["label"] in ("pass", "fail")]
    if len(rows) < SIZE:
        print(f"warning: only {len(rows)} labelled rows; calibration needs {SIZE}")
    results = asyncio.run(run_judge(rows))
    human, judged = [r["human"] for r in results], [r["judge"] for r in results]
    kappa = cohen_kappa(human, judged)
    agree = sum(h == j for h, j in zip(human, judged, strict=True)) / len(results)
    corrected = sum(r["prelabel"] != r["human"] for r in results)
    print(f"{len(results)} labelled answers; the reviewer changed {corrected} pre-labels")
    print(f"judge vs human: agreement {agree:.2f}, Cohen's kappa {kappa:.3f} "
          f"({'PASS' if kappa >= KAPPA_GATE else 'FAIL'}, gate {KAPPA_GATE})")  # fmt: skip
    print("\n          judge=pass  judge=fail")
    for h in ("pass", "fail"):
        print(f"human={h:4}  {sum(r['human'] == h and r['judge'] == 'pass' for r in results):9}"
              f"  {sum(r['human'] == h and r['judge'] == 'fail' for r in results):10}")  # fmt: skip
    by_behavior: dict[str, list[bool]] = {}
    for r in results:
        by_behavior.setdefault(r["expected_behavior"], []).append(r["human"] == r["judge"])
    print("\nagreement by expected behavior:")
    for b, hits in sorted(by_behavior.items()):
        print(f"  {b:20} {sum(hits)}/{len(hits)}")
    disagreements = [r for r in results if r["human"] != r["judge"]]
    print(f"\n{len(disagreements)} disagreements:")
    for r in disagreements:
        print(f"  {r['id']} human={r['human']} judge={r['judge']}: {r['reasoning'][:160]}")
    report = {"labelled": len(results), "agreement": round(agree, 3), "kappa": round(kappa, 3),
              "gate": KAPPA_GATE, "prelabels_changed": corrected, "rows": results}  # fmt: skip
    REPORT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {REPORT}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["export", "score"])
    args = parser.parse_args()
    if args.command == "export":
        export()
    else:
        score()


if __name__ == "__main__":
    main()
